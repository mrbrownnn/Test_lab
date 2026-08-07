"""The two AI-layer events: one model call, and one step of a turn.

    record_llm_call   every model call      ← llm/gemini.py, llm/openai.py
    record_step       every step of a turn  ← agent/orchestrator.py

"Phân tích tài chính giúp tôi" is up to five sequential model calls, tens of
seconds, and real money. HTTP reports exactly one number about all of that: 200.

Inside that 200 there might be an analyst that returned malformed JSON and left a
card blank, a response cut off at the token ceiling, or a prompt edit that
quadrupled token use. None of it shows in a status code. These two events are
where the service sees itself.
"""

from __future__ import annotations

from typing import Any

from .cost import estimate_cost
from .logger import add_usage, log
from .redact import mask_amounts

# Step statuses that mean the turn produced less than it should have. Split out
# so alerting can key on a name rather than re-deriving the list in a query.
DEGRADED_STATUSES = frozenset(
    {
        "llm_error",
        "schema_invalid",
        "skipped_max_steps",
        "incomplete",
        "numbers_changed",
        "empty",
        "review_failed",
        "deadline_exceeded",
    }
)


def record_llm_call(
    *,
    provider: str,
    model: str,
    duration_ms: float,
    prompt_tokens: int,
    completion_tokens: int,
    finish_reason: str | None = None,
    error: str | None = None,
    attempts: int = 1,
) -> float:
    """Log one model call and add its cost to the current request's total.

    Args:
        provider: ``"gemini"`` / ``"openai"``.
        model: The concrete model ID.
        duration_ms: Wall time of this call.
        prompt_tokens: Input tokens reported by the provider.
        completion_tokens: Output tokens reported by the provider.
        finish_reason: Provider's stop reason. ``"length"``/``"max_tokens"``
            means truncated output behind a 200.
        error: Error label when the call failed. Failed calls are logged too —
            they cost latency, and an error label is the only thing that explains
            a bad p99.
        attempts: HTTP attempts this call took. >1 means the provider is degraded.

    Returns:
        The USD cost recorded, so callers can assert on it in tests.

    Note:
        Cost accumulates per request via the ``request_id`` contextvar. Nothing
        about the prompt or the response text is logged — both carry the user's
        financial data.
    """
    usd_cost = estimate_cost(prompt_tokens, completion_tokens, provider=provider)
    add_usage(
        tokens=prompt_tokens + completion_tokens,
        usd_cost=usd_cost,
        llm_calls=1,
    )

    severity = "ERROR" if error else ("WARNING" if attempts > 1 else "INFO")
    log(
        "llm_call",
        severity=severity,
        provider=provider,
        model=model,
        duration_ms=duration_ms,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
        usd_cost=usd_cost,
        finish_reason=finish_reason,
        truncated=(finish_reason or "").lower() in {"length", "max_tokens"},
        attempts=attempts,
        error=error,
    )
    return usd_cost


def record_step(
    *,
    step: int,
    name: str,
    duration_ms: float,
    status: str,
    detail: dict[str, Any] | None = None,
) -> None:
    """Log one step of a turn: which step, how long, and how it went.

    Args:
        step: Step index within the turn. Only for ordering when reading logs —
            it is not the model-call budget, which is counted separately.
        name: ``"router"``, ``"budget"``, ``"planner"``, ``"reflection"``, ...
        duration_ms: Wall time for the step. 0.0 for steps that do no I/O.
        status: ``"ok"`` or one of :data:`DEGRADED_STATUSES`.
        detail: Extra structured fields. **Codes, counts and booleans only.**
            Any string value is amount-masked on the way out, because the
            temptation to drop "just this one value" in here for debugging is
            constant and the reviewer will not always catch it.

    Note:
        This is the field that answers "why was the answer thin?" — a turn where
        every step is ``ok`` and a turn where the third analyst came back
        ``schema_invalid`` are indistinguishable from the outside.
    """
    log(
        "agent_step",
        severity="WARNING" if status in DEGRADED_STATUSES else "INFO",
        step=step,
        name=name,
        duration_ms=duration_ms,
        status=status,
        degraded=status in DEGRADED_STATUSES,
        **({"detail": _scrub(detail)} if detail else {}),
    )


def _scrub(detail: dict[str, Any]) -> dict[str, Any]:
    """Mask anything amount-shaped in a detail payload, at any nesting depth."""
    out: dict[str, Any] = {}
    for key, value in detail.items():
        if isinstance(value, str):
            out[key] = mask_amounts(value)
        elif isinstance(value, dict):
            out[key] = _scrub(value)
        elif isinstance(value, (list, tuple)):
            out[key] = [mask_amounts(v) if isinstance(v, str) else v for v in value]
        else:
            out[key] = value
    return out
