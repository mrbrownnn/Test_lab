"""The shared contract every model provider satisfies.

The rest of the system only knows this interface. Gemini or OpenAI is a detail
behind it.

This is the thinnest abstraction that still works: one method, one return type.
Thin on purpose — thick enough to swap providers with an environment variable,
not thick enough to hide token counts and per-call latency, which are the two
numbers an operator cannot do without.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Protocol


@dataclass(slots=True)
class LLMResult:
    """The result of one model call.

    Attributes:
        text: What the model generated. Empty string if it returned nothing.
        prompt_tokens: Input tokens. 0 when the provider does not report them.
        completion_tokens: Output tokens. 0 when the provider does not report them.
        finish_reason: Why generation stopped. ``"length"`` means it was cut off
            at the token limit — HTTP is still 200 but the answer is truncated,
            which is the failure most likely to reach a user unnoticed.
        attempts: How many HTTP attempts this call took. >1 means the provider
            was degraded; worth alerting on before it becomes user-visible.
        raw: The provider's raw JSON, kept for debugging when parsing fails.
            Never logged — it contains the full prompt echo on some providers.
    """

    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    finish_reason: Optional[str] = None
    attempts: int = 1
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def truncated(self) -> bool:
        """Did the model stop because it ran out of output budget?"""
        return (self.finish_reason or "").lower() in {"length", "max_tokens"}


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
        """Call the model once, retrying transient failures internally.

        Args:
            system: System instruction (role, constraints, expected schema).
            user: The user-side content for this turn.
            json_mode: Ask the provider for valid JSON rather than prose. This is
                a native provider feature where available — it is materially more
                reliable than instructing the model in the prompt, and callers
                should not assume the two are equivalent.

        Returns:
            A normalised LLMResult, even when the model returns empty content.

        Raises:
            LLMError: The call failed and is not worth retrying, or every retry
                was exhausted. ``retryable`` says which.
        """
        ...

    async def aclose(self) -> None:
        """Release the connection pool. Called on service shutdown."""
        ...


class LLMError(RuntimeError):
    """A model call failed.

    Attributes:
        status: HTTP status, or None when the request never got a response.
        retryable: Whether a later attempt could plausibly succeed. The worker
            uses this to decide nack-and-redeliver versus straight to DLQ — the
            distinction between "the provider is having a moment" and "our key is
            wrong", which need entirely different responses.
        attempts: How many attempts were made before giving up.
        body: Truncated provider response body, for diagnosis.
    """

    def __init__(
        self,
        message: str,
        *,
        status: Optional[int] = None,
        retryable: bool = False,
        attempts: int = 1,
        body: Any = None,
    ):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.attempts = attempts
        self.body = body
