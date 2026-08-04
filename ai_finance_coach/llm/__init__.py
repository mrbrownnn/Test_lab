"""Model-call layer — DO NOT EDIT.

    base.py     the shared contract: LLMResult, LLMClient, LLMError
    gemini.py   HTTP client for Google Gemini
    openai.py   HTTP client for OpenAI

No vendor SDK, no agent framework. Just `httpx` and JSON — exactly like a real
AI service running on the web.
"""

from __future__ import annotations

from typing import Optional

from ai_finance_coach.settings import MODEL_PROVIDER

from .base import LLMClient, LLMError, LLMResult

_client: Optional[LLMClient] = None


def get_client() -> LLMClient:
    """One client shared by the whole process.

    Reusing a single ``httpx.AsyncClient`` means reusing the connection pool:
    no fresh TLS handshake per call. For a service that calls the model several
    times per request, that is hundreds of milliseconds a turn.
    """
    global _client
    if _client is None:
        if MODEL_PROVIDER == "openai":
            from .openai import OpenAIClient

            _client = OpenAIClient()
        elif MODEL_PROVIDER == "gemini":
            from .gemini import GeminiClient

            _client = GeminiClient()
        else:
            # Failing at startup is deliberate: a misconfiguration must surface
            # at deploy time, not on the first user request.
            raise ValueError(
                f"MODEL_PROVIDER={MODEL_PROVIDER!r} is invalid. Pick 'gemini' or 'openai'."
            )
    return _client


async def close_client() -> None:
    """Close the connection pool on shutdown — called from the lifespan."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


__all__ = ["get_client", "close_client", "LLMClient", "LLMResult", "LLMError"]
