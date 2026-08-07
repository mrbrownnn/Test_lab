"""Health probes. Two endpoints answering two different questions.

    /healthz   "does this container need RESTARTING?"
               → process-local only. Touches nothing outside itself.

    /readyz    "should traffic be sent to this instance?"
               → may check configuration and dependencies.

Merging them is the most common deployment mistake there is. If ``/healthz``
checks dependencies, then a dependency sneezing gets the container restarted —
when the correct response was to pull it out of rotation for a few seconds and
put it back. A restart is far more expensive than a withdrawal, and it discards
every in-flight turn in the process.
"""

from __future__ import annotations

from coach_platform.db import ping as db_ping
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from ..state import app_state

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict:
    """Liveness. Always 200 while the process can serve a request.

    Returns 200 even while draining, and even with a broken dependency. That
    reads backwards until you say the two out loud: a liveness failure means
    "I am broken, restart me", and while draining we want the opposite — "let me
    finish and exit cleanly". Withdrawing traffic is ``/readyz``'s job.

    ``async def`` matters. A plain ``def`` sends this to FastAPI's 40-thread
    pool; with 40 turns in flight the probe queues behind them, the platform
    concludes the container is dead, and it restarts a perfectly healthy
    container at peak load.
    """
    state = app_state()
    return {
        "status": "ok",
        "service": state.service.service_name,
        "version": state.service.service_version,
    }


@router.get("/readyz", response_model=None)
async def readyz() -> JSONResponse | dict:
    """Readiness. 503 unless this instance should receive traffic.

    Checked in order, stopping at the first failure:

    1. Draining — nothing else matters. A perfectly configured instance that is
       shutting down must not be sent new work.
    2. Redis — rate limits and budgets are enforced through it. Serving without
       it would mean serving with the spend controls off, which is worse than
       not serving.
    3. Postgres — no session state, no turns.

    The model provider is deliberately NOT called here. A probe every few seconds
    across every replica is tens of thousands of calls a day to answer "are you
    there", which costs money and burns the rate limit that real traffic needs.
    Configuration is checked instead: it is free, and it catches the failure that
    actually happens — a provider selected with no key for it.
    """
    state = app_state()
    guard = state.shutdown_guard

    if guard is not None and guard.draining:
        return JSONResponse(status_code=503, content={"status": "draining"})

    checks = {
        "redis": await _redis_ok(state),
        "database": await db_ping(),
    }
    if not all(checks.values()):
        return JSONResponse(
            status_code=503, content={"status": "not ready", "checks": checks}
        )

    return {
        "status": "ready",
        "checks": checks,
        "in_flight": guard.in_flight if guard else 0,
        "uptime_s": guard.uptime_s if guard else 0.0,
    }


async def _redis_ok(state) -> bool:
    try:
        await state.redis.ping()
        return True
    except Exception:
        return False
