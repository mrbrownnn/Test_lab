"""The shared contract for every model provider — DO NOT EDIT.

The whole service only knows this interface. Gemini or OpenAI is a detail that
sits behind it.

This is the **thinnest possible** abstraction: one function, one return type.
Enough to swap providers with an environment variable, and not thick enough to
hide the things that matter most — token counts and per-call latency.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Protocol


@dataclass
class LLMResult:
    """The result of one model call.

    ``prompt_tokens`` / ``completion_tokens`` are what Block 4 turns into money.
    Every provider returns them, only under different field names — translating
    them onto these two names is each client's job.

    Attributes:
        text: What the model generated. Empty string if it returned nothing.
        prompt_tokens: Input tokens. 0 when the provider does not report them.
        completion_tokens: Output tokens. 0 when the provider does not report them.
        finish_reason: Why generation stopped. ``"length"`` means it was cut off
            at the token limit — HTTP is still 200 but the answer is truncated.
        raw: The provider's raw JSON, for debugging when parsing fails.
    """

    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    finish_reason: Optional[str] = None
    raw: dict = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        """Total tokens for the call, used to accumulate cost in Block 4."""
        return self.prompt_tokens + self.completion_tokens


class LLMClient(Protocol):
    """The contract every provider client has to satisfy.

    Attributes:
        name: Provider name, logged in the ``provider`` field.
        model: The specific model ID in use.
    """

    name: str
    model: str

    async def complete(
        self, *, system: str, user: str, json_mode: bool = False
    ) -> LLMResult:
        """Call the model once.

        Args:
            system: System instruction (role, constraints, expected schema).
            user: The user-side content for this turn.
            json_mode: Force the model to return valid JSON instead of prose.

        Returns:
            A normalised LLMResult, even when the model returns empty content.

        Raises:
            LLMError: When the call fails on the network or with HTTP >= 400.
        """
        ...

    async def aclose(self) -> None:
        """Close the connection pool. Called by the lifespan on shutdown."""
        ...


class LLMError(RuntimeError):
    """A model call failed. Carries the status so upper layers can classify it.

    Telling 429/5xx (worth retrying) apart from other 4xx (bad key, bad model —
    retrying is pointless) is the foundation of Level 2. At Level 1 we only need
    to log it correctly.
    """

    def __init__(self, message: str, *, status: Optional[int] = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body
