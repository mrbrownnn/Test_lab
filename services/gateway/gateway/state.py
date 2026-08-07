"""Process-wide singletons, built once at startup.

Held in one object rather than as module globals so tests can substitute the
whole thing, and so it is obvious at a glance what this service depends on.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Protocol

from coach_platform import EventBus, Limiter, Principal, StaticVerifier, TokenVerifier
from coach_platform.config import AuthSettings, LimitSettings, ServiceSettings
from coach_core.runtime import ShutdownGuard
from coach_platform.queue import TurnQueue
from redis.asyncio import Redis


class Verifier(Protocol):
    def verify(self, token: str) -> Principal: ...


@dataclass
class AppState:
    redis: Redis
    limiter: Limiter
    events: EventBus
    queue: TurnQueue
    verifier: Verifier
    limits: LimitSettings
    service: ServiceSettings
    # Set by the lifespan once signal handlers are armed. Readiness reads it;
    # None means the process is still starting and has nothing to drain yet.
    shutdown_guard: Optional[ShutdownGuard] = None
    # How many reverse proxies we actually operate in front of this service.
    # 0 means X-Forwarded-For is not trusted at all — the safe default, because
    # a wrong non-zero value here silently disables IP rate limiting.
    trusted_proxy_count: int = 0


_state: Optional[AppState] = None


def set_app_state(state: Optional[AppState]) -> None:
    global _state
    _state = state


def app_state() -> AppState:
    if _state is None:
        raise RuntimeError("application state has not been initialised")
    return _state


def build_verifier(cfg: AuthSettings) -> Verifier:
    """Construct the token verifier named in configuration.

    The dev verifier exists so the gateway has ONE auth code path instead of an
    ``if dev`` branch through the handlers. A branch in the auth layer is a
    branch that a misconfiguration can reach in production.
    """
    if cfg.auth_mode == "dev":
        return StaticVerifier(cfg.dev_tokens)
    return TokenVerifier(
        issuer=cfg.oidc_issuer,
        audience=cfg.oidc_audience,
        jwks_url=cfg.oidc_jwks_url,
    )
