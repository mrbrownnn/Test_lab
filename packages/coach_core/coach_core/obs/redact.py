"""Keep financial data out of the logs.

The absolute rule for this service: ``profile`` holds a real person's income,
debts and spending.

    Loggable      counts, lengths, booleans, token totals.
    Never logged  the values themselves.

This is not a minor slip if it goes wrong. Logs get shipped to other systems,
retained for months, and read by more people than the database ever is. Under
Nghị định 13/2023/NĐ-CP a person's financial information is sensitive personal
data, and a log line is a disclosure like any other.
"""

from __future__ import annotations

import re
from typing import Any

# Standalone runs of 4+ digits, with or without Vietnamese thousands separators.
# Deliberately broad: over-masking a log line costs nothing, under-masking one
# is a disclosure.
_AMOUNT_LIKE = re.compile(r"\b\d{1,3}(?:[.,]\d{3})+\b|\b\d{4,}\b")


def shape_of(profile: Any) -> dict[str, Any]:
    """Summarise the SHAPE of a financial profile for logging.

    Says what the profile contains and how much of it, never what the values are.

    Args:
        profile: The financial profile. May be a dict, None, or something else
            entirely — all three have to be survivable.

    Returns:
        ``{"present": False}`` when it is not a dict, otherwise::

            {"present": True,
             "has_income": bool,
             "expense_categories": int,
             "debt_count": int,
             "has_goal": bool}

    Examples:
        >>> shape_of({"monthly_income": 8_000_000,
        ...           "expenses": {"Housing": 2_400_000, "Food": 600_000},
        ...           "debts": [{"name": "Car"}]})
        {'present': True, 'has_income': True, 'expense_categories': 2, \
'debt_count': 1, 'has_goal': False}

    Note:
        Income of 0 gives ``has_income=False``, not True — a profile with a
        recorded zero income and one with no income recorded are the same thing
        for every downstream decision.
    """
    if not isinstance(profile, dict):
        return {"present": False}
    return {
        "present": True,
        "has_income": bool(profile.get("monthly_income")),
        "expense_categories": len(profile.get("expenses") or {}),
        "debt_count": len(profile.get("debts") or []),
        "has_goal": bool(profile.get("savings_goal")),
    }


def mask_amounts(text: str) -> str:
    """Replace anything that looks like an amount with ``<amount>``.

    The backstop for free text that has to be logged at all — a provider error
    message quoting the request body, a validation error naming a rejected value.
    Structured fields should use :func:`shape_of` and never reach this.

    Examples:
        >>> mask_amounts("thu nhập 8.000.000đ, nợ 500000")
        'thu nhập <amount>đ, nợ <amount>'
    """
    return _AMOUNT_LIKE.sub("<amount>", text or "")


def safe_error(exc: BaseException, limit: int = 200) -> str:
    """Render an exception for logging: type, masked message, truncated.

    Provider errors routinely echo the request back, and the request contains the
    profile. Logging ``str(exc)`` verbatim is the most common way financial data
    reaches stdout without anyone deciding that it should.
    """
    return f"{type(exc).__name__}: {mask_amounts(str(exc))[:limit]}"
