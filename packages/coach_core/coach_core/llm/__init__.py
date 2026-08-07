"""Model-call layer.

    base.py       the shared contract: LLMResult, LLMClient, LLMError
    transport.py  shared HTTP client, split timeouts, retry classification
    gemini.py     Google Gemini
    openai.py     OpenAI

No vendor SDK, no agent framework — ``httpx`` and JSON.
"""

from __future__ import annotations

from typing import Optional

from coach_core.settings import CoreSettings, LLMConfigError, require_llm_config

from .base import LLMClient, LLMError, LLMResult

_client: Optional[LLMClient] = None


def _build(cfg: CoreSettings) -> LLMClient:
    if cfg.model_provider == "openai":
        from .openai import OpenAIClient

        return OpenAIClient(cfg)
    if cfg.model_provider == "gemini":
        from .gemini import GeminiClient

        return GeminiClient(cfg)
    raise LLMConfigError(f"model_provider={cfg.model_provider!r} is not a known provider.")


def get_client() -> LLMClient:
    """The process-wide client, built on first use.

    One client means one connection pool: no fresh TLS handshake per call, which
    matters on a turn that makes up to five of them.

    Raises:
        LLMConfigError: The selected provider has no usable key. Surfaced here,
            at the first attempt to call a model, rather than at import — so that
            the reasoning layer, the money parser and the conversation manager
            all stay importable and testable without a provider key.
    """
    global _client
    if _client is None:
        _client = _build(require_llm_config())
    return _client


def set_client(client: Optional[LLMClient]) -> None:
    """Install a client explicitly. For tests and for the worker's own wiring."""
    global _client
    _client = client


async def close_client() -> None:
    """Release the connection pool on shutdown."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


__all__ = [
    "get_client",
    "set_client",
    "close_client",
    "LLMClient",
    "LLMResult",
    "LLMError",
    "LLMConfigError",
]
