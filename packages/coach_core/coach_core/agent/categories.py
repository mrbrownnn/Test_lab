"""Spending-category normalisation — DO NOT EDIT.

Principle: **LLM output is untrusted input.** The model returns free-form text —
"Rent", "rent ", "RENT", "personal care" are four different strings. Without
normalisation one person ends up with four separate housing lines in their
profile.
"""

from __future__ import annotations

CANONICAL_EXPENSE_CATEGORIES = [
    "Housing",
    "Utilities",
    "Food",
    "Transportation",
    "Healthcare",
    "Entertainment",
    "Personal",
    "Savings",
    "Other",
]

EXPENSE_ALIASES: dict[str, str] = {
    "housing": "Housing",
    "rent": "Housing",
    "mortgage": "Housing",
    "home": "Housing",
    "utilities": "Utilities",
    "utility": "Utilities",
    "electric": "Utilities",
    "electricity": "Utilities",
    "internet": "Utilities",
    "phone": "Utilities",
    "water": "Utilities",
    "gas_bill": "Utilities",
    "food": "Food",
    "groceries": "Food",
    "grocery": "Food",
    "dining": "Food",
    "restaurants": "Food",
    "transportation": "Transportation",
    "transport": "Transportation",
    "car": "Transportation",
    "gas": "Transportation",
    "fuel": "Transportation",
    "transit": "Transportation",
    "healthcare": "Healthcare",
    "health": "Healthcare",
    "medical": "Healthcare",
    "insurance": "Healthcare",
    "entertainment": "Entertainment",
    "fun": "Entertainment",
    "subscriptions": "Entertainment",
    "streaming": "Entertainment",
    "personal": "Personal",
    "clothing": "Personal",
    "personal_care": "Personal",
    "savings": "Savings",
    "investing": "Savings",
    "retirement": "Savings",
    "other": "Other",
    "misc": "Other",
    "miscellaneous": "Other",
}


def normalize_category(key: str) -> str:
    """Fold a free-form expense key onto exactly one canonical category.

    Args:
        key: The category label the model produced, in any shape — mixed case,
            stray whitespace, hyphens, or empty.

    Returns:
        One of ``CANONICAL_EXPENSE_CATEGORIES``. Unrecognised input returns
        ``"Other"`` rather than raising: one expense filed under the wrong group
        is still better than a 500.

    Examples:
        >>> normalize_category("Rent")
        'Housing'
        >>> normalize_category("  personal-care ")
        'Personal'
        >>> normalize_category("crypto")
        'Other'
    """
    if not key:
        return "Other"
    cleaned = key.strip().replace("-", "_").replace(" ", "_").lower()
    if cleaned in EXPENSE_ALIASES:
        return EXPENSE_ALIASES[cleaned]
    # The model sometimes returns a canonical label with the wrong casing —
    # a prompt is a request, not a constraint.
    for canonical in CANONICAL_EXPENSE_CATEGORIES:
        if cleaned == canonical.lower():
            return canonical
    return "Other"
