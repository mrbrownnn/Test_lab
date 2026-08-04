"""Service entrypoint — DO NOT EDIT.

    uvicorn ai_finance_coach.main:app --reload      # dev
    python -m ai_finance_coach.main                 # run directly

Open http://localhost:8000 to chat with the coach.
Probes: /healthz and /readyz

This file does exactly three things: wire up routers, attach middleware, declare
the lifespan. There is no business logic here — that is the sign of a clean
entrypoint.
"""

from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from ai_finance_coach import observability as obs
from ai_finance_coach.api import health, routes
from ai_finance_coach.llm import close_client
from ai_finance_coach.runtime.lifecycle import shutdown_guard
from ai_finance_coach.settings import (
    DRAIN_DELAY_S,
    PORT,
    SERVICE_NAME,
    SERVICE_VERSION,
    api_key_configured,
    model_label,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """arm() runs AFTER uvicorn installs its own signal handler — see runtime/lifecycle.py.

    The two `try` blocks below keep the service bootable while TODO 3.2 / 3.3 are
    still unimplemented — see the explanation in
    ai_finance_coach/observability/__init__.py. Until they are done you lose
    graceful shutdown (and Block 5 will fail), but you can still chat from minute
    one.
    """
    try:
        shutdown_guard.arm()
    except NotImplementedError as exc:
        obs.todo_pending(exc)
    except ValueError as exc:
        # `signal.signal()` can only be called from the MAIN THREAD. Real uvicorn
        # always runs the lifespan on the main thread so this branch never fires
        # there — but TestClient and notebooks do not, and we do not want the
        # whole test suite to collapse for an environmental reason.
        # Record it instead of swallowing it silently: if this line shows up in
        # PRODUCTION logs, graceful shutdown is not working.
        obs.log("signal_arm_skipped", severity="WARNING", reason=str(exc))

    obs.log(
        "service_started",
        service=SERVICE_NAME,
        version=SERVICE_VERSION,
        model=model_label(),
        drain_delay_s=DRAIN_DELAY_S,
    )
    yield

    try:
        waited = await shutdown_guard.wait_for_drain(DRAIN_DELAY_S)
    except NotImplementedError as exc:
        obs.todo_pending(exc)
        waited = 0.0

    await close_client()
    obs.log("service_stopped", service=SERVICE_NAME, drained_s=waited)


app = FastAPI(title="AI Financial Coach", version=SERVICE_VERSION, lifespan=lifespan)


@app.middleware("http")
async def request_context(request: Request, call_next):
    """Attach a request_id, count in-flight requests, write one access log line.

    Accepts ``X-Request-Id`` from the client/proxy when present (so logs stitch
    together across layers) and generates one otherwise. It is echoed back in the
    response header — in Block 5, when a request fails mid-redeploy, this is the
    only thing that tells you whether it landed on the old or the new container.
    """
    rid = request.headers.get("X-Request-Id") or obs.new_request_id()
    token = obs.request_id_var.set(rid)
    shutdown_guard.enter()
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-Id"] = rid
        return response
    finally:
        shutdown_guard.leave()
        obs.log_access(
            method=request.method,
            path=request.url.path,
            status=status,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        obs.request_id_var.reset(token)


app.include_router(health.router)
app.include_router(routes.router)


if __name__ == "__main__":
    import uvicorn

    if not api_key_configured():
        print("⚠️  Thiếu API key cho MODEL_PROVIDER đang chọn.")
        print("   PowerShell : $env:GOOGLE_API_KEY='...'")
        print("   bash/zsh   : export GOOGLE_API_KEY='...'")
        print("   Xem .env.example để biết cần key nào.")
        print()

    # The cloud assigns PORT and does NOT let you pick it. Hardcoding 8000 is a
    # failed deploy in Block 5.
    uvicorn.run(app, host="0.0.0.0", port=PORT)
