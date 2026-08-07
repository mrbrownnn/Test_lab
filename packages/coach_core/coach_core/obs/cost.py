"""Turn tokens into money.

Prices are read from the environment, never hardcoded. A provider changes its
price list and you change config and restart — you do not rebuild an image. This
is an operational parameter, not a program constant.

**Prices are per provider.** Switching ``MODEL_PROVIDER`` switches the price
table with it. A single flat pair of price variables shared across providers
makes ``usd_cost`` silently wrong after a provider swap: nothing raises, and you
find out when the number stops matching the invoice.

Resolution order:

    1. ``<PROVIDER>_PRICE_PER_1K_INPUT`` / ``_OUTPUT`` from the environment
    2. the defaults below

The defaults below were current when this was written. Prices change; check
https://ai.google.dev/pricing and https://openai.com/api/pricing and override in
config. Treat a stale default as a reporting bug, not a rounding error.
"""

from __future__ import annotations

import os
from decimal import Decimal

from coach_core.settings import settings

# USD per 1000 tokens, per provider: (input, output).
_DEFAULT_PRICES: dict[str, tuple[str, str]] = {
    "gemini": ("0.00030", "0.00250"),
    "openai": ("0.00040", "0.00160"),
}

# The old flat, provider-less variable names. If one is still set, it is doing
# nothing — and someone believes they changed the price. Say so loudly rather
# than ignoring it silently.
_STALE_VARS = ("PRICE_PER_1K_INPUT", "PRICE_PER_1K_OUTPUT")


def stale_price_vars() -> list[str]:
    """Provider-less price variables still present in the environment."""
    return [name for name in _STALE_VARS if os.getenv(name)]


def price_per_1k(direction: str, provider: str | None = None) -> Decimal:
    """Unit price for 1000 tokens of the selected provider.

    Args:
        direction: ``"INPUT"`` or ``"OUTPUT"``.
        provider: Override the configured provider. For back-filling the ledger
            after a provider switch, where the row's own provider is what counts,
            not the one currently configured.

    Returns:
        USD per 1000 tokens as a Decimal.
    """
    name = provider or settings().model_provider
    index = 0 if direction.upper() == "INPUT" else 1
    fallback = _DEFAULT_PRICES.get(name, _DEFAULT_PRICES["gemini"])[index]
    raw = os.getenv(f"{name.upper()}_PRICE_PER_1K_{direction.upper()}", fallback)
    try:
        return Decimal(raw)
    except (ArithmeticError, ValueError):
        return Decimal(fallback)


def estimate_cost(
    prompt_tokens: int, completion_tokens: int, provider: str | None = None
) -> float:
    """USD cost of one model call.

    Args:
        prompt_tokens: Input tokens billed.
        completion_tokens: Output tokens billed.
        provider: Which provider's price list to use. Defaults to the configured
            one.

    Returns:
        Cost in USD, rounded to 8 decimal places. Decimal internally because
        these get summed into a per-user budget that gates access — float drift
        across a few hundred thousand rows is the difference between enforcing a
        limit and approximately enforcing it.

    Examples:
        >>> round(estimate_cost(1000, 1000, provider="gemini"), 6)
        0.0028
        >>> estimate_cost(0, 0)
        0.0
    """
    cost = (
        Decimal(max(prompt_tokens, 0)) * price_per_1k("INPUT", provider)
        + Decimal(max(completion_tokens, 0)) * price_per_1k("OUTPUT", provider)
    ) / Decimal(1000)
    return float(round(cost, 8))
