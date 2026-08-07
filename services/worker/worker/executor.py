"""Runs one turn: claim it, execute it, record what it cost, publish the result.

This is where the deadline chain described in ``coach_platform.config`` is
actually enforced. Everything else in that chain is configuration; this module is
the code that makes ``turn_deadline_s`` a bound rather than a comment.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass
from typing import Any, Optional

from coach_core import obs
from coach_core.agent import run_turn
from coach_core.llm import LLMError
from coach_core.settings import settings as core_settings
from coach_platform import (
    AuditRepository,
    EventBus,
    LiveEvent,
    Limiter,
    SessionRepository,
    TurnJob,
    TurnRepository,
    UsageRepository,
)
from coach_platform.db import transaction
from coach_platform.limits import budget_key
from coach_platform.models import TurnStatus


@dataclass(frozen=True)
class ExecutionOutcome:
    """What happened, and what the queue should do about it.

    Attributes:
        status: Terminal status written to the turn row.
        retryable: Whether redelivery could plausibly help. This is the field
            that decides nack-versus-ack, and getting it wrong is expensive in
            both directions: retrying a bad API key burns the redelivery budget
            discovering the same thing five times, and acking a transient
            provider blip throws away a turn the user is still waiting for.
    """

    status: TurnStatus
    retryable: bool = False
    reason: Optional[str] = None


class TurnExecutor:
    def __init__(
        self,
        *,
        events: EventBus,
        limiter: Limiter,
        turn_deadline_s: float,
        estimated_tokens: float,
    ) -> None:
        self._events = events
        self._limiter = limiter
        self._deadline_s = turn_deadline_s
        self._estimated_tokens = estimated_tokens

    async def execute(self, job: TurnJob) -> ExecutionOutcome:
        """Run one turn end to end.

        Returns:
            An outcome the caller turns into ack or nack.

        Note:
            The turn is claimed with a conditional ``QUEUED → RUNNING`` update.
            Pub/Sub delivers at least once, so two workers receiving the same job
            is normal operation — what must not happen is both of them paying for
            it. The loser acks and moves on.
        """
        with obs.bind_request_id(job.request_id):
            async with transaction() as db:
                if not await TurnRepository(db).mark_running(job.turn_id):
                    obs.log(
                        "turn_already_claimed",
                        turn_id=str(job.turn_id),
                        # Not an incident. At-least-once delivery working as
                        # designed, and the claim doing its job.
                        severity="INFO",
                    )
                    return ExecutionOutcome(status=TurnStatus.RUNNING)

            await self._publish(job.turn_id, "running", {})
            started = time.perf_counter()

            try:
                # THE DEADLINE. Without it, a turn is bounded only by the sum of
                # its per-call read timeouts — five calls at 45s each is 225s,
                # far past any drain window, so SIGTERM during a rollout kills it
                # mid-sentence. The bound has to exist at the level of the whole
                # turn, not per call.
                async with asyncio.timeout(self._deadline_s):
                    result = await self._run(job)
            except asyncio.TimeoutError:
                return await self._fail(
                    job,
                    status=TurnStatus.DEADLINE_EXCEEDED,
                    reason="turn_deadline_exceeded",
                    # Redelivering will hit the same wall. What is needed is a
                    # smaller request or a faster provider, not another attempt.
                    retryable=False,
                    duration_ms=(time.perf_counter() - started) * 1000,
                )
            except LLMError as exc:
                return await self._fail(
                    job,
                    status=TurnStatus.FAILED,
                    reason=f"llm_error:{exc.status or 'transport'}",
                    # The client already classified this. A 429 or 5xx is worth
                    # another delivery; a 401 is not.
                    retryable=exc.retryable,
                    duration_ms=(time.perf_counter() - started) * 1000,
                )
            except Exception as exc:  # noqa: BLE001
                return await self._fail(
                    job,
                    status=TurnStatus.FAILED,
                    reason="internal_error",
                    retryable=False,
                    duration_ms=(time.perf_counter() - started) * 1000,
                    error=obs.safe_error(exc),
                )

            return await self._succeed(job, result, started)

    async def _run(self, job: TurnJob) -> dict[str, Any]:
        """Load state, run the agent, persist the result.

        The agent runs OUTSIDE the database transaction on purpose. It takes tens
        of seconds; holding a connection open for that would exhaust the pool at
        a handful of concurrent turns, and a pool exhausted by work that is not
        using the database is the worst kind of self-inflicted outage.
        """
        cfg = core_settings()

        async with transaction() as db:
            sessions = SessionRepository(db)
            session_row = await sessions.get_owned(job.session_id, job.user_id)
            if session_row is None:
                raise RuntimeError("session disappeared between accept and execute")
            state = await sessions.load_state(
                session_row,
                history_limit=cfg.history_max_messages,
                idle_timeout_s=cfg.session_idle_timeout_s,
            )
            turn = await TurnRepository(db).get_owned(job.turn_id, job.user_id)
            message = turn.user_message if turn else ""

        result = await run_turn(str(job.session_id), message, session=state)

        async with transaction() as db:
            sessions = SessionRepository(db)
            session_row = await sessions.get_owned(job.session_id, job.user_id)
            if session_row is not None:
                await sessions.save_state(session_row, state)
                await sessions.append_messages(
                    job.session_id,
                    [("user", message), ("assistant", result.get("reply", ""))],
                )
            await self._record_usage(db, job, result)

        return result

    async def _record_usage(
        self, db: Any, job: TurnJob, result: dict[str, Any]
    ) -> None:
        """Write the turn's spend to the ledger and settle the reservation.

        The ledger is the source of truth, separate from the logs on purpose:
        logs are sampled, rotated and dropped, and a bill gets reconciled against
        this.
        """
        totals = obs.peek_usage()
        cfg = core_settings()

        await UsageRepository(db).record(
            user_id=job.user_id,
            turn_id=job.turn_id,
            provider=cfg.model_provider,
            model=cfg.model_name,
            step_name="turn",
            prompt_tokens=0,
            completion_tokens=int(totals["tokens"]),
            usd_cost=float(totals["usd_cost"]),
        )

        # Correct the up-front reservation to what was actually spent. Only the
        # difference is applied, so a crash before this line leaves the user
        # over-charged rather than under-charged — the right direction to fail.
        await self._limiter.settle_budget(
            budget_key(job.user_id),
            estimated=self._estimated_tokens,
            actual=float(totals["tokens"]),
        )

    async def _succeed(
        self, job: TurnJob, result: dict[str, Any], started: float
    ) -> ExecutionOutcome:
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        steps = result.get("steps") or []
        confidence = (result.get("cards") or {}).get("confidence")

        async with transaction() as db:
            await TurnRepository(db).finish(
                job.turn_id,
                status=TurnStatus.SUCCEEDED,
                reply=result.get("reply"),
                steps=steps,
                confidence=confidence,
            )
            await TurnRepository(db).append_event(
                job.turn_id,
                kind="succeeded",
                payload={
                    "reply": result.get("reply"),
                    "cards": result.get("cards"),
                    "steps": steps,
                },
            )

        await self._publish(
            job.turn_id,
            "succeeded",
            {"reply": result.get("reply"), "cards": result.get("cards"), "steps": steps},
        )
        obs.log(
            "turn_completed",
            turn_id=str(job.turn_id),
            duration_ms=duration_ms,
            step_count=len(steps),
            degraded=any(s.get("status") in obs.DEGRADED_STATUSES for s in steps),
        )
        return ExecutionOutcome(status=TurnStatus.SUCCEEDED)

    async def _fail(
        self,
        job: TurnJob,
        *,
        status: TurnStatus,
        reason: str,
        retryable: bool,
        duration_ms: float,
        error: Optional[str] = None,
    ) -> ExecutionOutcome:
        """Record a failure and tell the user something true about it.

        A failed turn still gets a reply. "Something went wrong, nothing was
        charged" is a worse answer than a real one and a far better answer than
        an SSE stream that simply stops.
        """
        async with transaction() as db:
            await TurnRepository(db).finish(
                job.turn_id,
                status=status,
                reply=_APOLOGY.get(status, _APOLOGY[TurnStatus.FAILED]),
                failure_reason=reason,
            )
            await TurnRepository(db).append_event(
                job.turn_id, kind=status.value, payload={"reason": reason}
            )
            await AuditRepository(db).record(
                action="turn_failed",
                user_id=job.user_id,
                request_id=job.request_id,
                detail={"reason": reason, "retryable": retryable},
            )

        await self._publish(job.turn_id, status.value, {"reason": reason})
        obs.log(
            "turn_failed",
            severity="ERROR",
            turn_id=str(job.turn_id),
            reason=reason,
            retryable=retryable,
            duration_ms=round(duration_ms, 1),
            error=error,
        )
        return ExecutionOutcome(status=status, retryable=retryable, reason=reason)

    async def _publish(self, turn_id: uuid.UUID, kind: str, payload: dict) -> None:
        """Fan out to whoever is streaming. Never fails the turn.

        The durable copy is already in Postgres, so a pub/sub failure costs the
        client a slightly later delivery on reconnect. Losing the ANSWER because
        the notification failed would be a far worse trade.
        """
        try:
            async with transaction() as db:
                event = await TurnRepository(db).append_event(
                    turn_id, kind=kind, payload=payload
                )
                sequence = event.sequence
            await self._events.publish(
                LiveEvent(
                    turn_id=turn_id, sequence=sequence, kind=kind, payload=payload
                )
            )
        except Exception as exc:  # noqa: BLE001
            obs.log(
                "event_publish_failed",
                severity="WARNING",
                turn_id=str(turn_id),
                kind=kind,
                error=obs.safe_error(exc),
            )


_APOLOGY = {
    TurnStatus.FAILED: (
        "Xin lỗi, mình chưa xử lý được câu này. Bạn thử lại sau ít phút nhé."
    ),
    TurnStatus.DEADLINE_EXCEEDED: (
        "Câu hỏi này cần nhiều thời gian hơn mình có. Bạn thử chia nhỏ ra, "
        "ví dụ hỏi riêng về chi tiêu trước, rồi đến kế hoạch tiết kiệm."
    ),
}
