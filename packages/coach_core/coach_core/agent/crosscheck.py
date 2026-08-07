"""Cross-check model-extracted amounts against what the user actually wrote.

**The problem this exists for.** The reasoning layer is deterministic, which
guarantees that the same inputs produce the same advice. It guarantees nothing
about the inputs. Every amount reaching it came out of a language model: the
router extracting entities from a sentence, and three analysts producing figures
from a prompt. If an analyst reads "nợ 500 triệu" as 50 triệu, then Layer 6
confirms the plan is feasible, Layer 7 passes the checklist, Layer 8 preserves
every number, and the user receives advice that is wrong, internally consistent,
and wearing the appearance of having been verified seven times over.

Determinism makes a mistake reproducible. It does not make it go away.

**What this module does about it.** Two independent readings of the same
sentence — the model's, and a regex parser that knows Vietnamese magnitude words
— are compared. Where they disagree by more than a configured factor, the
parser's reading wins for router-extracted values (it read the actual sentence),
and analyst-produced values are flagged rather than silently accepted, because
there is no second reading to fall back on.

**What it deliberately does not do.** It does not validate that an amount is
*sensible* — that is Layer 2's job and it needs the whole picture. This module
answers one narrow question: does this number plausibly correspond to what the
human typed?
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from coach_core.settings import settings

from .money import parse_all_money, parse_money


@dataclass(frozen=True)
class Discrepancy:
    """One amount that does not match the source text.

    Attributes:
        field_path: Where it lives, e.g. ``"debts[0].amount"``.
        model_value: What the model produced.
        text_value: The nearest amount actually present in the source, if any.
        ratio: ``text_value / model_value``. Far from 1.0 means a magnitude slip.
        severity: ``"corrected"`` when we overrode it, ``"flagged"`` when we
            could only record it.
    """

    field_path: str
    model_value: float
    text_value: float | None
    ratio: float | None
    severity: str

    @property
    def code(self) -> str:
        return f"amount_mismatch:{self.field_path}"


@dataclass
class CrossCheckResult:
    """Outcome of checking one payload against its source text."""

    discrepancies: list[Discrepancy] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.discrepancies

    @property
    def flagged(self) -> list[Discrepancy]:
        """Mismatches we could not fix — these must reach the user as a caveat."""
        return [d for d in self.discrepancies if d.severity == "flagged"]

    def as_log_fields(self) -> dict[str, Any]:
        """Codes and counts only. The values themselves are the user's money."""
        return {
            "crosscheck_mismatches": [d.code for d in self.discrepancies],
            "crosscheck_corrected": sum(1 for d in self.discrepancies if d.severity == "corrected"),
            "crosscheck_flagged": len(self.flagged),
        }


def _mismatched(model_value: float, text_value: float, factor: float) -> bool:
    """Do two readings of the same amount disagree by more than ``factor``?

    Only magnitude slips are caught, not rounding. The threshold is deliberately
    wide: the goal is to catch "10 triệu read as 10", not to argue with the model
    about whether 2.4 million is 2,400,000.
    """
    if model_value == 0 or text_value == 0:
        return model_value != text_value
    ratio = text_value / model_value
    return ratio >= factor or ratio <= 1 / factor


def check_extracted(
    values: Mapping[str, float | None],
    source_text: str,
    *,
    factor: float | None = None,
) -> tuple[dict[str, float | None], CrossCheckResult]:
    """Correct router-extracted amounts against the sentence they came from.

    Args:
        values: Field name → the model's amount. None values pass through.
        source_text: The user's ORIGINAL message. Not the sanitised form — the
            sanitiser folds homoglyphs and strips characters, and a magnitude
            word is exactly the kind of thing that can be altered in the process.
        factor: Disagreement threshold. Defaults to
            ``settings().magnitude_mismatch_factor``.

    Returns:
        ``(corrected_values, result)``. Where the sentence contains an explicit
        magnitude word and the model's number disagrees, the parsed value wins:
        the regex read the user's actual words, the model paraphrased them.

    Examples:
        >>> vals, res = check_extracted({"monthly_income": 10}, "lương 10 triệu")
        >>> vals["monthly_income"], res.discrepancies[0].severity
        (10000000.0, 'corrected')
    """
    threshold = factor if factor is not None else settings().magnitude_mismatch_factor
    from_text = parse_money(source_text)
    out: dict[str, float | None] = dict(values)
    result = CrossCheckResult()

    if from_text is None:
        # No magnitude word in the sentence — nothing to compare against, and
        # guessing would be worse than accepting. "thu nhập 8000000" is a
        # perfectly good way to state an amount.
        return out, result

    for name, model_value in values.items():
        if model_value is None:
            continue
        if not _mismatched(model_value, from_text, threshold):
            continue
        result.discrepancies.append(
            Discrepancy(
                field_path=name,
                model_value=model_value,
                text_value=from_text,
                ratio=(from_text / model_value) if model_value else None,
                severity="corrected",
            )
        )
        out[name] = from_text

    return out, result


def check_itemised(
    items: Sequence[Mapping[str, Any]] | None,
    amount_key: str,
    source_text: str,
    *,
    prefix: str,
    factor: float | None = None,
) -> tuple[list[dict[str, Any]], CrossCheckResult]:
    """Correct amounts in a LIST of extracted items (debts, expenses).

    :func:`check_extracted` compares against the first amount in the sentence,
    which is right for a single field and wrong here: "nợ thẻ 50 triệu, vay mua
    xe 300 triệu" carries two, and comparing both against 50 triệu would corrupt
    the second one.

    Items are matched positionally when the counts line up (the model reads the
    sentence left to right and so does the parser), and otherwise by
    :func:`_best_scale_match`.

    Args:
        items: Extracted items, each a mapping containing ``amount_key``.
        amount_key: Which key holds the money value.
        source_text: The user's original message.
        prefix: Field path prefix for reporting, e.g. ``"debts"``.
        factor: Disagreement threshold.

    Returns:
        ``(corrected_items, result)``.
    """
    threshold = factor if factor is not None else settings().magnitude_mismatch_factor
    result = CrossCheckResult()
    if not items:
        return list(items or []), result

    candidates = parse_all_money(source_text)
    out: list[dict[str, Any]] = [dict(item) for item in items]
    if not candidates:
        return out, result

    # When the model produced exactly as many items as the sentence has amounts,
    # they are almost certainly the same amounts in the same order — the model
    # reads left to right and so does the parser. Positional matching is both
    # more accurate and cheaper than any similarity heuristic here.
    positional = len(out) == len(candidates)

    for index, item in enumerate(out):
        value = item.get(amount_key)
        if not isinstance(value, (int, float)) or value == 0:
            continue
        nearest = candidates[index] if positional else _best_scale_match(float(value), candidates)
        if not _mismatched(float(value), nearest, threshold):
            continue
        result.discrepancies.append(
            Discrepancy(
                field_path=f"{prefix}[{index}].{amount_key}",
                model_value=float(value),
                text_value=nearest,
                ratio=nearest / value,
                severity="corrected",
            )
        )
        item[amount_key] = nearest

    return out, result


def _best_scale_match(value: float, candidates: list[float]) -> float:
    """Pick the candidate the model was most plausibly reading when it wrote ``value``.

    The failure being diagnosed is a DROPPED MAGNITUDE WORD: the user wrote
    "300 triệu" and the model returned 300. So the right candidate is the one
    whose ratio to ``value`` sits closest to a clean power of a thousand, not
    the one closest in absolute size.

    Choosing "nearest ratio to 1.0" instead — an earlier version — matches
    "300 triệu" against 50 triệu whenever 50 triệu is also in the sentence,
    because 50_000_000/300 is numerically closer to 1 than 300_000_000/300 is.
    That corrupts the value it was supposed to repair.
    """

    def distance(candidate: float) -> float:
        ratio = candidate / value
        if ratio <= 0:
            return float("inf")
        # Distance, in decades, from the nearest thousand-multiple (10^0, 10^3,
        # 10^6, 10^9).
        decades = math.log10(ratio)
        return abs(decades - 3 * round(decades / 3))

    return min(candidates, key=distance)


def merge(*results: CrossCheckResult) -> CrossCheckResult:
    """Combine several cross-check results into one."""
    combined = CrossCheckResult()
    for result in results:
        combined.discrepancies.extend(result.discrepancies)
    return combined


def check_analyst_amounts(
    payload: Mapping[str, Any],
    source_texts: Iterable[str] = (),
    known_amounts: Iterable[float] = (),
    *,
    factor: float | None = None,
) -> CrossCheckResult:
    """Flag analyst amounts that are out of scale with the material analysed.

    Args:
        payload: A validated analyst result (BudgetAnalysis, SavingsStrategy,
            DebtReduction), already through pydantic.
        source_texts: The user's own messages, parsed for Vietnamese magnitude
            expressions ("10 triệu").
        known_amounts: Amounts already stored in the profile, as numbers. Passed
            separately because they are no longer text — ``parse_all_money`` needs
            a magnitude word and a bare ``8000000`` has none, so routing stored
            values through the text parser silently contributes nothing.
        factor: Disagreement threshold.

    Returns:
        A result whose discrepancies are all ``"flagged"``. Nothing is corrected
        here: unlike router extraction there is no authoritative second reading
        to substitute, so the honest move is to record the doubt and let it
        surface as a caveat rather than to silently keep or silently drop it.

    Note:
        Analysts legitimately compute new numbers — a monthly payment is not
        expected to appear verbatim in the input. This check is therefore about
        ORDER OF MAGNITUDE against the largest known amount, not exact matching:
        a savings figure larger than any amount the user ever mentioned is the
        signal worth acting on.
    """
    threshold = factor if factor is not None else settings().magnitude_mismatch_factor
    known = [amount for text in source_texts for amount in parse_all_money(text or "")]
    known.extend(float(a) for a in known_amounts if a)
    result = CrossCheckResult()
    if not known:
        return result

    ceiling = max(known) * threshold
    for path, value in _walk_amounts(payload):
        if value > ceiling:
            result.discrepancies.append(
                Discrepancy(
                    field_path=path,
                    model_value=value,
                    text_value=max(known),
                    ratio=(max(known) / value) if value else None,
                    severity="flagged",
                )
            )
    return result


# Field names whose values are money. Checked by name rather than by "any float"
# because an analyst result also carries months, counts and interest rates, and
# flagging a 12-month horizon as an implausible amount would train everyone to
# ignore this check.
_AMOUNT_FIELDS = frozenset(
    {
        "amount",
        "monthly_payment",
        "monthly_saving",
        "total",
        "target",
        "principal",
        "balance",
        "so_tien",
        "muc_tieu",
    }
)


def _walk_amounts(node: Any, path: str = "") -> list[tuple[str, float]]:
    """Collect ``(path, value)`` for every money-bearing field, at any depth."""
    found: list[tuple[str, float]] = []
    if isinstance(node, Mapping):
        for key, value in node.items():
            child = f"{path}.{key}" if path else str(key)
            if key in _AMOUNT_FIELDS and isinstance(value, (int, float)):
                found.append((child, float(value)))
            else:
                found.extend(_walk_amounts(value, child))
    elif isinstance(node, (list, tuple)):
        for index, value in enumerate(node):
            found.extend(_walk_amounts(value, f"{path}[{index}]"))
    return found
