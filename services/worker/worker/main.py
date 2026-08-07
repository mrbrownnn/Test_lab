"""Worker entrypoint: consume turn jobs, run them, exit cleanly.

The worker is the SLOW half of the system. It scales on queue depth rather than
request rate, and it drains slowly because the thing it is draining genuinely
takes tens of seconds.

It also serves ``/healthz`` and ``/readyz``, because Cloud Run requires an HTTP
listener even for a pull-subscription worker — and because a worker with no
probes is a worker nobody can tell is wedged.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Optional

import uvicorn
from coach_core import obs
from coach_core.llm import close_client
from coach_core.runtime import ShutdownGuard
from coach_platform.config import (
    DatabaseSettings,
    LimitSettings,
    QueueSettings,
    RedisSettings,
    ServiceSettings,
    WorkerSettings,
)
from coach_platform.db import dispose_engine, init_engine, ping as db_ping, transaction
from coach_platform.events import EventBus
from coach_platform.limits import Limiter
from coach_platform.queue import Delivery, build_queue
from coach_platform.repository import TurnRepository
from redis.asyncio import Redis
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .executor import TurnExecutor


class Worker:
    """Consumes turn jobs until told to stop."""

    def __init__(self) -> None:
        self.service = ServiceSettings()
        self.cfg = WorkerSettings()
        self.limits = LimitSettings()
        self.redis = Redis.from_url(str(RedisSettings().redis_url), decode_responses=True)
        self.queue = build_queue(QueueSettings())
        self.limiter = Limiter(self.redis)

        # Constructing the guard VALIDATES the deadline chain: it refuses when a
        # single turn cannot finish inside the drain window. An inconsistent pair
        # fails the process at startup instead of during a production rollout,
        # which is the only time the mistake would otherwise become visible.
        self.guard = ShutdownGuard(
            drain_timeout_s=self.cfg.drain_timeout_s,
            max_unit_duration_s=self.cfg.turn_deadline_s,
        )
        self.executor = TurnExecutor(
            events=EventBus(self.redis),
            limiter=self.limiter,
            turn_deadline_s=self.cfg.turn_deadline_s,
            estimated_tokens=float(self.limits.estimated_tokens_per_turn),
        )
        self._tasks: set[asyncio.Task] = set()
        self._sweeper: Optional[asyncio.Task] = None

    async def run(self) -> None:
        init_engine(DatabaseSettings())  # type: ignore[call-arg]
        self.guard.arm()
        self._sweeper = asyncio.create_task(self._sweep_stalled_turns())

        obs.log(
            "service_started",
            service=self.service.service_name,
            version=self.service.service_version,
            role="worker",
            turn_deadline_s=self.cfg.turn_deadline_s,
            drain_timeout_s=self.cfg.drain_timeout_s,
        )

        try:
            async for delivery in self.queue.subscribe(prefetch=self.cfg.prefetch):
                if self.guard.draining:
                    # Hand it back rather than starting work we cannot finish.
                    # Another replica — or this one after it restarts — picks it
                    # up immediately, instead of the turn dying with the process.
                    await _nack(delivery)
                    break
                task = asyncio.create_task(self._handle(delivery))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
        finally:
            await self._shutdown()

    async def _handle(self, delivery: Delivery) -> None:
        self.guard.enter()
        try:
            outcome = await self.executor.execute(delivery.job)
            if outcome.retryable and delivery.attempt < QueueSettings().max_delivery_attempts:
                await _nack(delivery)
            else:
                # Ack non-retryable failures too. The turn row already records
                # what went wrong and the user already has an answer; leaving the
                # message to redeliver would re-run a turn we know will fail the
                # same way, at full price.
                await _ack(delivery)
        except Exception as exc:  # noqa: BLE001
            obs.log(
                "delivery_handler_crashed",
                severity="ERROR",
                turn_id=str(delivery.job.turn_id),
                error=obs.safe_error(exc),
            )
            await _nack(delivery)
        finally:
            self.guard.leave()

    async def _sweep_stalled_turns(self) -> None:
        """Periodically fail turns stuck in RUNNING past any plausible deadline.

        A worker killed between claiming a turn and finishing it leaves a row no
        redelivery can resolve, because the claim only moves QUEUED rows. Without
        this the turn stays RUNNING forever and the client's stream never
        terminates — which reads to the user as the app having hung.
        """
        while not self.guard.draining:
            await asyncio.sleep(self.cfg.stalled_turn_sweep_s)
            try:
                async with transaction() as db:
                    reclaimed = await TurnRepository(db).reclaim_stalled(
                        running_longer_than_s=self.cfg.stalled_turn_sweep_s
                    )
                if reclaimed:
                    obs.log("stalled_turns_reclaimed", severity="WARNING", count=reclaimed)
            except Exception as exc:  # noqa: BLE001
                obs.log("sweep_failed", severity="ERROR", error=obs.safe_error(exc))

    async def _shutdown(self) -> None:
        if self._sweeper:
            self._sweeper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._sweeper

        waited = await self.guard.wait_for_drain()

        # Anything still running has exceeded the drain window. Cancelling is
        # correct: the turn deadline already bounds a healthy turn well inside
        # this window, so whatever is left here is stuck, and the stalled-turn
        # sweep will mark it rather than leaving a client waiting.
        for task in list(self._tasks):
            task.cancel()

        await self.queue.close()
        await close_client()
        await self.redis.aclose()
        await dispose_engine()
        obs.log(
            "service_stopped",
            service=self.service.service_name,
            role="worker",
            drained_s=waited,
            abandoned=len(self._tasks),
        )


async def _ack(delivery: Delivery) -> None:
    result = delivery.ack()
    if asyncio.iscoroutine(result):
        await result


async def _nack(delivery: Delivery) -> None:
    result = delivery.nack()
    if asyncio.iscoroutine(result):
        await result


_worker: Optional[Worker] = None


async def healthz(_request: Request) -> JSONResponse:
    """Liveness: 200 while the process is alive, including while draining."""
    service = ServiceSettings()
    return JSONResponse(
        {
            "status": "ok",
            "service": service.service_name,
            "version": service.service_version,
            "role": "worker",
        }
    )


async def readyz(_request: Request) -> JSONResponse:
    """Readiness: is this worker able to take on new turns?"""
    if _worker is None:
        return JSONResponse({"status": "starting"}, status_code=503)
    if _worker.guard.draining:
        return JSONResponse({"status": "draining"}, status_code=503)
    if not await db_ping():
        return JSONResponse(
            {"status": "not ready", "checks": {"database": False}}, status_code=503
        )
    return JSONResponse(
        {
            "status": "ready",
            "in_flight": _worker.guard.in_flight,
            "uptime_s": _worker.guard.uptime_s,
        }
    )


@contextlib.asynccontextmanager
async def _lifespan(_app):
    global _worker
    _worker = Worker()
    task = asyncio.create_task(_worker.run())
    yield
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


app = Starlette(
    routes=[Route("/healthz", healthz), Route("/readyz", readyz)],
    lifespan=_lifespan,
)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=ServiceSettings().port)  # noqa: S104
