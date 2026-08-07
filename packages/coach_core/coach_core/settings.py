"""Domain configuration for the coach core.

This module holds only what the *domain* needs: which model to call, how long to
wait for it, how much of a conversation to carry. Anything about HTTP ports,
databases, queues or drain windows belongs to the service that owns those
concerns, not here — that separation is what lets the worker and the gateway
import the same core without inheriting each other's config surface.

Values are read from the environment exactly once, on first call to
:func:`settings`. There is no other source and no runtime mutation.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

Provider = Literal["gemini", "openai"]


class LLMConfigError(RuntimeError):
    """The selected provider is not callable with the current configuration."""


class CoreSettings(BaseSettings):
    """Domain settings. Constructed once via :func:`settings`."""

    model_config = SettingsConfigDict(
        env_prefix="", env_file=".env", extra="ignore", frozen=True
    )

    # ── Provider ────────────────────────────────────────────────────────
    # Which provider serves traffic is an OPERATIONAL decision (price, quota,
    # latency, region), not an architectural one. Ops must be able to switch it
    # without a developer. What is NOT free is output reliability: see
    # docs/adr/0005-provider-abstraction.md before assuming the swap is neutral.
    model_provider: Provider = "gemini"

    gemini_model: str = "gemini-2.5-flash"
    openai_model: str = "gpt-4.1-mini"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    openai_base_url: str = "https://api.openai.com/v1"

    google_api_key: str = ""
    openai_api_key: str = ""

    # ── Per-call network budget ─────────────────────────────────────────
    # Split rather than a single number: a provider that is slow to *generate*
    # is normal, a provider slow to *connect* is broken, and the two deserve
    # different patience. The total turn deadline that contains these lives in
    # the worker (see services/worker/worker/config.py) — this is the leaf.
    llm_connect_timeout_s: float = Field(default=5.0, gt=0)
    llm_read_timeout_s: float = Field(default=45.0, gt=0)
    llm_max_connections: int = Field(default=50, gt=0)
    llm_max_keepalive: int = Field(default=20, gt=0)

    # ── Turn shape ──────────────────────────────────────────────────────
    # Caps ANALYSIS model calls per turn: 1 router + up to 3 analysts. The
    # response generator sits outside this budget and only runs when there is
    # finished advice to phrase, so the true worst case is max_analysis_calls+1.
    #
    # This is a per-turn cap only. The cap that actually protects the bill is
    # per-user token budget, enforced in the gateway.
    max_analysis_calls: int = Field(default=4, ge=2, le=8)
    max_input_chars: int = Field(default=4000, ge=200, le=20000)

    # ── Conversation ────────────────────────────────────────────────────
    # A COST parameter, not a quality one: every message kept is tokens paid for
    # on every later turn. Bounded by tokens as well as count, because 16 short
    # messages and 16 essays are not the same purchase.
    history_max_messages: int = Field(default=16, ge=2, le=64)
    history_max_tokens: int = Field(default=3000, ge=200)
    session_idle_timeout_s: float = Field(default=1800, gt=0)
    router_min_confidence: float = Field(default=0.6, ge=0, le=1)

    # ── Correctness guards ──────────────────────────────────────────────
    # A model-extracted amount is rejected when it disagrees with what the user
    # actually wrote by more than this factor. See coach_core.domain.money.
    magnitude_mismatch_factor: float = Field(default=100.0, gt=1)

    @property
    def api_key_env_name(self) -> str:
        return "OPENAI_API_KEY" if self.model_provider == "openai" else "GOOGLE_API_KEY"

    @property
    def api_key(self) -> str:
        key = self.openai_api_key if self.model_provider == "openai" else self.google_api_key
        return key.strip()

    @property
    def model_name(self) -> str:
        return self.openai_model if self.model_provider == "openai" else self.gemini_model

    @property
    def model_label(self) -> str:
        """Fully qualified name, for logs and readiness output."""
        return f"{self.model_provider}:{self.model_name}"

    @property
    def api_key_configured(self) -> bool:
        """Is there a key for the CURRENTLY SELECTED provider?

        Checks exactly one key, not "some key exists". Setting GOOGLE_API_KEY
        while model_provider=openai starts the process fine and dies on the
        first real user request — this is what readiness exists to catch.

        Deliberately NOT a construction-time validator: pure domain code
        (conversation trimming, reasoning, money parsing) must stay importable
        and testable on a machine with no provider key at all.
        """
        return bool(self.api_key)


@lru_cache(maxsize=1)
def settings() -> CoreSettings:
    """The process-wide domain settings.

    Cached rather than module-level so tests can clear it
    (``settings.cache_clear()``) and so import never raises on a machine that has
    no key configured — construction is deferred to first real use.
    """
    return CoreSettings()


def require_llm_config() -> CoreSettings:
    """Return settings, refusing when the selected provider cannot be called.

    Called by the LLM client factory — the one place where a missing key is
    actually fatal. Raising here rather than at import keeps the failure close
    to the cause and keeps the rest of the core usable without a key.
    """
    cfg = settings()
    if not cfg.api_key_configured:
        raise LLMConfigError(
            f"model_provider={cfg.model_provider!r} but {cfg.api_key_env_name} is empty."
        )
    return cfg
