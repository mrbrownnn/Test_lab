"""Currency: VND — DO NOT EDIT.

Every amount in this service is **Vietnamese dong**, stored as an integer number
of dong (not thousands, not millions).

    "10 triệu"    →  10_000_000
    "2,4 triệu"   →   2_400_000
    "600 nghìn"   →     600_000

WHY A DEDICATED PARSER WHEN THE MODEL ALREADY EXTRACTS NUMBERS

The model reads "10 triệu" and returns... sometimes ``10000000``, sometimes
``10``, sometimes ``400`` because it silently converted to USD. All three are
valid JSON, all three pass pydantic, and only the first is right.

Being off by a factor of a million makes every downstream analysis meaningless —
with no exception raised and no schema test catching it. Hence a deterministic
layer that cross-checks against the user's original sentence: see
``infer_scale()``.

WHY NOT float FOR MONEY

float is acceptable here because we only estimate budgets, we do not keep
books. Do not carry this over to a real payment system — there it has to be
integer dong or ``Decimal``.
"""

from __future__ import annotations

import re
from typing import Optional

# Vietnamese magnitude words. Order inside the regex matters: "nghìn tỷ" has to
# be tried before "tỷ", otherwise "tỷ" matches first and we lose the larger
# magnitude.
SCALES = {
    "nghìn tỷ": 1_000_000_000_000,
    "nghin ty": 1_000_000_000_000,
    "tỷ": 1_000_000_000,
    "ty": 1_000_000_000,
    "triệu": 1_000_000,
    "trieu": 1_000_000,
    "tr": 1_000_000,
    "nghìn": 1_000,
    "nghin": 1_000,
    "ngàn": 1_000,
    "ngan": 1_000,
    "k": 1_000,
}

_NUMBER = r"(\d+(?:[.,]\d+)?)"
_SCALE_WORDS = "|".join(sorted(SCALES, key=len, reverse=True))
_MONEY_PATTERN = re.compile(rf"{_NUMBER}\s*({_SCALE_WORDS})\b", re.I)


def _to_number(raw: str) -> float:
    """Convert a Vietnamese-style number string to float.

    ``"2,4"`` is two point four, not two thousand four hundred. In ``"2.400"``
    the dot is a thousands separator. They are told apart by how many digits
    follow the separator.
    """
    raw = raw.strip()
    if "," in raw:
        return float(raw.replace(".", "").replace(",", "."))
    if "." in raw:
        parts = raw.split(".")
        # "2.400" -> thousands separator;  "2.4" -> decimal
        if len(parts[-1]) == 3:
            return float(raw.replace(".", ""))
    return float(raw)


def parse_money(text: str) -> Optional[float]:
    """Extract the first amount in a sentence, converted to dong.

    Args:
        text: What the user wrote.

    Returns:
        The amount in dong, or None if no magnitude word was found.
        A bare number with no unit ("8000") returns None — see ``infer_scale``.

    Examples:
        >>> parse_money("lương của tôi 10 triệu")
        10000000.0
        >>> parse_money("tiền nhà 2,4 triệu")
        2400000.0
        >>> parse_money("tiền ăn 600 nghìn")
        600000.0
        >>> parse_money("thu nhập 8000") is None
        True
    """
    match = _MONEY_PATTERN.search(text or "")
    if not match:
        return None
    return _to_number(match.group(1)) * SCALES[match.group(2).lower()]


def parse_all_money(text: str) -> list[float]:
    """Every amount in a sentence, converted to dong.

    Unlike :func:`parse_money`, which takes the first, this is for cross-checking
    against everything the user has said — a message can carry an income, a rent
    and a debt at once, and any of them may be what an analyst was reasoning from.

    Examples:
        >>> parse_all_money("lương 10 triệu, nhà 2,4 triệu, nợ 500 nghìn")
        [10000000.0, 2400000.0, 500000.0]
        >>> parse_all_money("không có số nào")
        []
    """
    return [
        _to_number(m.group(1)) * SCALES[m.group(2).lower()]
        for m in _MONEY_PATTERN.finditer(text or "")
    ]


def infer_scale(value: Optional[float], source_text: str) -> Optional[float]:
    """Correct a model-extracted value when its magnitude disagrees with the sentence.

    Args:
        value: The number the model returned.
        source_text: The user's original sentence, used for cross-checking.

    Returns:
        The corrected value, or ``value`` unchanged if nothing looks suspicious.

    How it decides:
        It only steps in when the original sentence carries an explicit unit
        ("triệu", "nghìn", ...) AND the model's number is off by at least a
        factor of 100 from the one we parsed ourselves. The threshold is
        deliberately wide: we want to catch "10 triệu → 10", not argue with the
        model about rounding.

    Examples:
        >>> infer_scale(10, "lương 10 triệu")          # model forgot the magnitude
        10000000.0
        >>> infer_scale(10_000_000, "lương 10 triệu")  # model already correct
        10000000.0
        >>> infer_scale(8_000_000, "thu nhập 8000000")  # no unit, leave it alone
        8000000.0
    """
    if value is None:
        return None
    from_text = parse_money(source_text)
    if from_text is None or from_text == 0:
        return value
    if value == 0:
        return from_text
    ratio = from_text / value
    return from_text if ratio >= 100 or ratio <= 0.01 else value


def format_vnd(amount: float) -> str:
    """Format money the Vietnamese way, using dots as thousands separators.

    Examples:
        >>> format_vnd(8_000_000)
        '8.000.000đ'
        >>> format_vnd(0)
        '0đ'
    """
    return f"{amount:,.0f}".replace(",", ".") + "đ"
