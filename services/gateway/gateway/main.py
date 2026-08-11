"""Gateway entrypoint.

Wires routers, attaches middleware, declares the lifespan. No business logic
lives here — that is what a clean entrypoint looks like.

The gateway is deliberately the SHORT-LIVED half of the system. Every request it
serves finishes in milliseconds; the expensive work is queued to the worker. That
asymmetry is what lets this process drain in seconds and scale on request rate,
while the worker drains slowly and scales on queue depth.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from coach_core import obs
from coach_core.llm import close_client
from coach_core.runtime import ShutdownGuard
from coach_platform.config import (
    AuthSettings,
    DatabaseSettings,
    LimitSettings,
    QueueSettings,
    RedisSettings,
    ServiceSettings,
)
from coach_platform.db import dispose_engine, init_engine
from coach_platform.events import EventBus
from coach_platform.limits import Limiter
from coach_platform.queue import build_queue
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis

from .routes import health, turns
from .state import AppState, app_state, build_verifier, set_app_state

# The gateway holds no long request of its own, so its drain window is short.
# The number that matters here is "longer than the slowest handler", and the
# slowest handler is an SSE stream, which is cancelled rather than waited for.
GATEWAY_DRAIN_S = 10.0
GATEWAY_MAX_REQUEST_S = 5.0


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    service = ServiceSettings()
    redis = Redis.from_url(str(RedisSettings().redis_url), decode_responses=True)
    init_engine(DatabaseSettings())  # type: ignore[call-arg]

    guard = ShutdownGuard(
        drain_timeout_s=GATEWAY_DRAIN_S,
        max_unit_duration_s=GATEWAY_MAX_REQUEST_S,
    )
    state = AppState(
        redis=redis,
        limiter=Limiter(redis),
        events=EventBus(redis),
        queue=build_queue(QueueSettings()),
        verifier=build_verifier(AuthSettings()),
        limits=LimitSettings(),
        service=service,
        shutdown_guard=guard,
    )
    set_app_state(state)

    # Armed AFTER uvicorn has installed its own handlers, which is why this is in
    # the lifespan and not at import. Armed earlier, the handler we remember is
    # Python's default and uvicorn overwrites ours immediately afterwards.
    try:
        guard.arm()
    except ValueError as exc:
        # signal.signal() is main-thread only. Real uvicorn always runs the
        # lifespan on the main thread; TestClient does not. Recorded rather than
        # swallowed — seeing this line in production means graceful shutdown is
        # not active.
        obs.log("signal_arm_skipped", severity="WARNING", reason=str(exc))

    if stale := obs.stale_price_vars():
        # Someone believes they changed the price. They did not — these variables
        # are provider-less and no longer read. Silence here means a cost report
        # that is wrong in a way nobody will catch until it meets an invoice.
        obs.log("stale_price_config", severity="WARNING", variables=stale)

    obs.log(
        "service_started",
        service=service.service_name,
        version=service.service_version,
        environment=service.environment,
        role="gateway",
    )
    yield

    waited = await guard.wait_for_drain()
    await state.queue.close()
    await close_client()
    await redis.aclose()
    await dispose_engine()
    obs.log("service_stopped", service=service.service_name, drained_s=waited)


app = FastAPI(
    title="AI Financial Coach",
    version=ServiceSettings().service_version,
    lifespan=lifespan,
    # No interactive docs in production: the schema names every endpoint and
    # every field, which is a free map for anyone probing.
    docs_url=None if ServiceSettings().environment == "production" else "/docs",
    redoc_url=None,
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    """Bind a request id, count in-flight work, write one access line.

    The inbound ``X-Request-Id`` is accepted when it is well-formed and replaced
    when it is not. Accepting it is what makes a trace stitch together across the
    proxy, the gateway and the worker; accepting it *unvalidated* is a
    log-injection primitive — a newline in that header forges whole log entries —
    and an unbounded cardinality source for the logging backend.
    """
    state = app_state()
    guard = state.shutdown_guard

    with obs.bind_request_id(request.headers.get("X-Request-Id")) as rid:
        if guard is not None:
            if guard.draining and request.url.path.startswith("/v1/"):
                # Refuse NEW work while draining. Accepting it now means the
                # client waits for something that will not be finished.
                return JSONResponse(
                    status_code=503,
                    content={"detail": "service is shutting down, retry shortly"},
                    headers={"Retry-After": "5", "X-Request-Id": rid},
                )
            guard.enter()

        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-Id"] = rid
            return response
        finally:
            if guard is not None:
                guard.leave()
            obs.log_access(
                method=request.method,
                # The ROUTE TEMPLATE, not the filled-in path. Per-id paths make
                # metric cardinality unbounded and the dashboard unreadable.
                path=_route_template(request),
                status=status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    return getattr(route, "path", request.url.path)


app.include_router(health.router)
app.include_router(turns.router)


# The development console, on the same origin as the API so it needs no CORS
# policy and no second deployable. Mounted only outside production, on the same
# reasoning as docs_url above: it ships a token box and talks to endpoints in a
# way that assumes AUTH_MODE=dev, and neither belongs on a public origin.
_WEB_DIR = Path(__file__).parent / "web"
if ServiceSettings().environment != "production" and _WEB_DIR.is_dir():
    app.mount("/ui", StaticFiles(directory=_WEB_DIR, html=True), name="ui")


if __name__ == "__main__":
    cfg = ServiceSettings()
    # The platform assigns PORT and does not let us choose it. A hardcoded 8000
    # is a failed deploy.
    uvicorn.run(app, host="0.0.0.0", port=cfg.port)  # noqa: S104
