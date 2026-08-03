"""Chuẩn hóa category chi tiêu — KHÔNG SỬA.

Nguyên tắc: **đầu ra của LLM là đầu vào không tin được.** Model trả về text tự
do — "Rent", "rent ", "RENT", "personal care" là bốn chuỗi khác nhau. Không
chuẩn hóa thì một người có 4 dòng tiền nhà trong hồ sơ.
"""

from __future__ import annotations

from typing import Dict

CANONICAL_EXPENSE_CATEGORIES = [
    "Housing", "Utilities", "Food", "Transportation", "Healthcare",
    "Entertainment", "Personal", "Savings", "Other",
]

EXPENSE_ALIASES: Dict[str, str] = {
    "housing": "Housing", "rent": "Housing", "mortgage": "Housing", "home": "Housing",
    "utilities": "Utilities", "utility": "Utilities", "electric": "Utilities",
    "electricity": "Utilities", "internet": "Utilities", "phone": "Utilities",
    "water": "Utilities", "gas_bill": "Utilities",
    "food": "Food", "groceries": "Food", "grocery": "Food", "dining": "Food",
    "restaurants": "Food",
    "transportation": "Transportation", "transport": "Transportation",
    "car": "Transportation", "gas": "Transportation", "fuel": "Transportation",
    "transit": "Transportation",
    "healthcare": "Healthcare", "health": "Healthcare", "medical": "Healthcare",
    "insurance": "Healthcare",
    "entertainment": "Entertainment", "fun": "Entertainment",
    "subscriptions": "Entertainment", "streaming": "Entertainment",
    "personal": "Personal", "clothing": "Personal", "personal_care": "Personal",
    "savings": "Savings", "investing": "Savings", "retirement": "Savings",
    "other": "Other", "misc": "Other", "miscellaneous": "Other",
}


def normalize_category(key: str) -> str:
    """Đưa một key chi tiêu tự do về đúng một category chuẩn.

    Args:
        key: Nhãn category do model sinh ra, dạng bất kỳ — có thể lẫn hoa
            thường, khoảng trắng thừa, gạch ngang, hoặc rỗng.

    Returns:
        Một giá trị trong ``CANONICAL_EXPENSE_CATEGORIES``. Không nhận ra thì
        trả ``"Other"`` chứ không ném lỗi: một khoản chi xếp nhầm nhóm vẫn tốt
        hơn một request 500.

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
    # Model đôi khi trả nhãn chuẩn nhưng sai hoa/thường — prompt là lời đề nghị,
    # không phải ràng buộc.
    for canonical in CANONICAL_EXPENSE_CATEGORIES:
        if cleaned == canonical.lower():
            return canonical
    return "Other"
