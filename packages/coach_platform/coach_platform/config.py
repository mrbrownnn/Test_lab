"""Platform configuration: everything the domain core deliberately does not know.

Split from ``coach_core.settings`` so the reasoning layer stays importable with
no database, no Redis and no identity provider — which is what keeps its test
suite fast and offline.

The one relationship worth reading carefully is the deadline chain in
:class:`WorkerSettings`.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal, Optional

from pydantic import Field, PostgresDsn, RedisDsn, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class _Base(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)


class DatabaseSettings(_Base):
    database_url: PostgresDsn
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=5, ge=0)
    # Bounded so a stuck query cannot hold a pool slot for the life of the
    # process. Shorter than any turn deadline: the database is not where a turn
    # is allowed to spend its time.
    db_command_timeout_s: float = Field(default=10.0, gt=0)
    db_echo: bool = False


class RedisSettings(_Base):
    redis_url: RedisDsn


class AuthSettings(_Base):
    auth_mode: Literal["oidc", "dev"] = "oidc"
    oidc_issuer: str = ""
    oidc_audience: str = ""
    oidc_jwks_url: str = ""
    # Only consulted when auth_mode="dev".
    dev_tokens: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _oidc_needs_its_config(self) -> AuthSettings:
        if self.auth_mode == "oidc" and not (
            self.oidc_issuer and self.oidc_audience and self.oidc_jwks_url
        ):
            raise ValueError(
                "auth_mode='oidc' requires OIDC_ISSUER, OIDC_AUDIENCE and OIDC_JWKS_URL."
            )
        return self


class LimitSettings(_Base):
    """Default limits. Per-user overrides live in the ``users`` table.

    Two independent dimensions, because they protect different things: the rate
    limit protects capacity and latency, the token budget protects the bill. A
    system with only the first can still be drained slowly; a system with only
    the second lets one client saturate every worker before it hits its ceiling.
    """

    turn_burst: int = Field(default=5, ge=1)
    turn_refill_per_second: float = Field(default=0.1, gt=0)  # ~6 turns/minute

    read_burst: int = Field(default=60, ge=1)
    read_refill_per_second: float = Field(default=2.0, gt=0)

    daily_token_budget: int = Field(default=200_000, ge=1000)
    # Charged up front, refunded down to actual on completion. Set from the p95
    # of real turns, not the mean: reserving the mean lets a user start several
    # expensive turns that each individually fit.
    estimated_tokens_per_turn: int = Field(default=6_000, ge=100)

    # Anonymous/IP-level limit applied before authentication, so an unauthenticated
    # flood cannot reach the token verifier at full rate.
    ip_burst: int = Field(default=30, ge=1)
    ip_refill_per_second: float = Field(default=1.0, gt=0)


class QueueSettings(_Base):
    queue_backend: Literal["pubsub", "memory"] = "pubsub"
    gcp_project_id: str = ""
    pubsub_topic: str = "coach-turns"
    pubsub_subscription: str = "coach-turns-worker"
    pubsub_dead_letter_topic: str = "coach-turns-dlq"
    max_delivery_attempts: int = Field(default=5, ge=1)


class ServiceSettings(_Base):
    """Shared HTTP-process settings."""

    service_name: str = "coach"
    service_version: str = "2.0.0"
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: str = "INFO"
    environment: Literal["local", "staging", "production"] = "local"


class WorkerSettings(_Base):
    """Timings for the process that actually runs turns.

    THE DEADLINE CHAIN

        llm_read_timeout  <  turn_deadline  <  drain_timeout  <  platform_timeout

    Each bound exists for a reason and none of them is decorative:

    - A single model call must be able to fail before the whole turn does,
      otherwise a hung provider consumes the entire turn budget and the turn
      cannot even report why it died.
    - A turn must fit inside the drain window, or SIGTERM during a rollout cuts
      an answer mid-sentence — the exact failure graceful shutdown exists to
      prevent.
    - The drain window must fit inside the platform's health-check timeout, or
      the platform kills the process while it is politely draining.

    The validator below enforces the middle link. :class:`ShutdownGuard` enforces
    it again at construction, so an inconsistent pair fails at startup rather
    than during a production rollout. The outer link is checked in CI against the
    Terraform value, since it lives outside this process.
    """

    turn_deadline_s: float = Field(default=120.0, gt=0)
    drain_timeout_s: float = Field(default=150.0, gt=0)
    prefetch: int = Field(default=4, ge=1)
    stalled_turn_sweep_s: float = Field(default=300.0, gt=0)

    @model_validator(mode="after")
    def _deadline_fits_inside_drain(self) -> WorkerSettings:
        if self.turn_deadline_s >= self.drain_timeout_s:
            raise ValueError(
                f"turn_deadline_s={self.turn_deadline_s} must be < "
                f"drain_timeout_s={self.drain_timeout_s}, otherwise a turn in "
                f"progress cannot finish inside the drain window."
            )
        if self.stalled_turn_sweep_s <= self.turn_deadline_s:
            raise ValueError(
                f"stalled_turn_sweep_s={self.stalled_turn_sweep_s} must be > "
                f"turn_deadline_s={self.turn_deadline_s}, otherwise the sweep "
                f"fails turns that are still legitimately running."
            )
        return self


class PlatformSettings(_Base):
    """Everything, assembled. Services construct only the parts they need."""

    database: Optional[DatabaseSettings] = None
    redis: Optional[RedisSettings] = None
    auth: Optional[AuthSettings] = None
    limits: LimitSettings = Field(default_factory=LimitSettings)
    queue: QueueSettings = Field(default_factory=QueueSettings)
    service: ServiceSettings = Field(default_factory=ServiceSettings)
    worker: WorkerSettings = Field(default_factory=WorkerSettings)


@lru_cache(maxsize=1)
def platform_settings() -> PlatformSettings:
    return PlatformSettings(
        database=DatabaseSettings(),  # type: ignore[call-arg]
        redis=RedisSettings(),  # type: ignore[call-arg]
        auth=AuthSettings(),
    )
