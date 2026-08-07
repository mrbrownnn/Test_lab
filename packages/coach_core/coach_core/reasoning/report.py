"""The advisory contract — the 7 sections every piece of advice must have.

This is what Layer 8 receives. The model's job is to say it well; the numbers,
the recommendations and their order are fixed before it is ever called.

    1. Đánh giá hiện trạng     where the user stands right now
    2. Các vấn đề chính        what to worry about, in order
    3. Kế hoạch theo giai đoạn what to do, in stages
    4. Phân bổ dòng tiền       where each dong goes each month
    5. Các giả định            what this advice takes for granted
    6. Rủi ro                  what would break the plan
    7. Khuyến nghị tiếp theo   what to do first, tomorrow

WHY THE ASSUMPTIONS SECTION IS NOT OPTIONAL

Every number in a financial plan rests on something unstated: that income holds,
that inflation is ignored, that the interest rate does not move. Advice that
hides its assumptions cannot be argued with, and advice that cannot be argued
with is not advice — it is a horoscope with decimals.

``render()`` produces the answer without any model call. That is not a
degraded path: it is the reference output, and the model's version is only
accepted when it preserves every number in it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from coach_core.agent.money import format_vnd

from . import rules
from .constraints import ConstraintReport
from .facts import Facts
from .insights import Insight
from .planner import Allocation, Plan, Stage
from .tradeoffs import TradeOff

# Amounts appear in the text as "8.000.000đ"; this is how we find them again to
# check the model did not quietly round one.
_AMOUNT = re.compile(r"\d[\d.]*đ")

# Characters that end the clause an amount belongs to. Used to attribute an
# amount to the words immediately in front of it rather than to the whole line.
_CLAUSE_SPLIT = re.compile(r"[,;:.()–—]|\s-\s")


def _nearest_distance(haystack: str, position: int, label: str) -> int | None:
    """Character distance from ``position`` to the closest mention of ``label``.

    None when the label does not appear at all.
    """
    words = [w for w in label.split() if len(w) > 2]
    if not words:
        return None
    best: int | None = None
    for word in words:
        start = 0
        while (hit := haystack.find(word, start)) != -1:
            distance = abs(hit - position)
            if best is None or distance < best:
                best = distance
            start = hit + 1
    return best


# Recommendation verbs and their negated forms. A rewrite containing both the
# affirmative we wrote and a negation we did not is the one failure mode where
# every number survives and the advice still reverses.
_NEGATION_PAIRS: tuple[tuple[str, str], ...] = (
    ("nên ", "chưa nên "),
    ("nên ", "không nên "),
    ("ưu tiên", "chưa ưu tiên"),
    ("ưu tiên", "không ưu tiên"),
    ("có thể", "chưa thể"),
)


def _pair_survives(haystack: str, label: str, amount: str, competing: list[str]) -> bool:
    """Is ``amount`` still closer to ``label`` than to any other label?

    RELATIVE proximity, not a fixed window. A fixed window fails exactly where it
    matters most: a short answer fits entirely inside any reasonable window, so
    every label counts as "near" every amount and a swap passes. Asking instead
    which label the amount sits *nearest to* is scale-free — it works on a
    two-line reply and on a page of prose, and a swap moves each amount to the
    wrong side of the comparison by construction.

    Args:
        haystack: The rewritten text, lowercased and whitespace-normalised.
        label: The clause this amount belongs to in the report.
        amount: The formatted amount.
        competing: Every other label in the report.

    Returns:
        True when the association survived. True also when the label simply does
        not appear in the rewrite — the model is allowed to drop a label it
        judged redundant, and there is then nothing to have got wrong.
    """
    needle = amount.lower()
    positions = []
    start = 0
    while (hit := haystack.find(needle, start)) != -1:
        positions.append(hit)
        start = hit + len(needle)
    if not positions:
        return False

    others = [other for other in competing if other != label and not _overlaps(other, label)]
    for position in positions:
        own = _nearest_distance(haystack, position, label)
        if own is None:
            return True
        rivals = [
            distance
            for other in others
            if (distance := _nearest_distance(haystack, position, other)) is not None
        ]
        if not rivals or own <= min(rivals):
            return True
    return False


def _overlaps(a: str, b: str) -> bool:
    """Do two labels share a significant word?

    Overlapping labels cannot be told apart by proximity, so they are excluded
    from each other's comparison rather than allowed to produce a false positive.
    """
    words_a = {w for w in a.split() if len(w) > 2}
    words_b = {w for w in b.split() if len(w) > 2}
    return bool(words_a & words_b)


def _label_for(line: str, amount: str) -> str:
    """The clause an amount sits in, normalised for comparison.

    "Mỗi tháng trả nợ 5.000.000đ, tiết kiệm 3.000.000đ" attributes 5.000.000đ to
    "mỗi tháng trả nợ" and 3.000.000đ to "tiết kiệm", so swapping the two is
    detectable. Falls back to the whole line when there is no clause boundary.
    """
    head = line.split(amount, 1)[0]
    clause = _CLAUSE_SPLIT.split(head)[-1] if head else ""
    return " ".join(clause.lower().split()) or " ".join(line.lower().split())


@dataclass
class AdvisoryReport:
    """One complete piece of financial advice, before it is phrased.

    Attributes:
        assessment: Section 1 lines.
        problems: Section 2 lines, most serious first.
        stages: Section 3, the staged plan.
        stage_notes: Detail per stage code, mostly analyst output.
        allocation: Section 4, or None when income is unknown.
        assumptions: Section 5.
        risks: Section 6.
        next_actions: Section 7, in priority order.
    """

    assessment: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    stages: list[Stage] = field(default_factory=list)
    stage_notes: dict[str, str] = field(default_factory=dict)
    allocation: Allocation | None = None
    assumptions: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    next_actions: list[str] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)
    confidence: str = "high"
    unverified_checks: list[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        """Nothing worth sending: no state, no problems, no plan."""
        return not (
            self.assessment or self.problems or self.stages or self.next_actions or self.allocation
        )

    def key_amounts(self) -> list[str]:
        """Every money figure appearing in the report, in order of appearance."""
        return [amount for _, amount in self.labelled_amounts()]

    def labelled_amounts(self) -> list[tuple[str, str]]:
        """Every amount paired with the label it belongs to.

        This is the unit Layer 8 is checked against, and the pairing is the whole
        point. Checking a *set* of amounts only asks "are all the numbers still
        somewhere in the text", which passes happily when the model swaps two of
        them:

            "trả nợ 5.000.000đ, tiết kiệm 3.000.000đ"
              → "trả nợ 3.000.000đ, tiết kiệm 5.000.000đ"

        Same numbers, every one present, advice reversed. Pairing catches it,
        because ``("Trả nợ", "5.000.000đ")`` is no longer in the text.

        Returns:
            ``(label, amount)`` pairs. The label is the allocation bucket for
            allocation rows, and the leading clause of the line otherwise.
        """
        pairs: list[tuple[str, str]] = []
        for line in [
            *self.assessment,
            *self.problems,
            *self.next_actions,
            *self.stage_notes.values(),
        ]:
            for amount in _AMOUNT.findall(line):
                pairs.append((_label_for(line, amount), amount))
        if self.allocation:
            # Allocation.items() yields (code, label, value).
            for _, label, value in self.allocation.items():
                pairs.append((" ".join(label.lower().split()), format_vnd(value)))
        return list(dict.fromkeys(pairs))

    def verify_rewrite(self, text: str) -> list[str]:
        """Check a Layer 8 rewrite against this report. Empty list means accept.

        Three distinct ways a rewrite can be wrong, all of which a plain
        "are the numbers still present" check waves through:

        1. **A pair went missing or was reattached.** The amount may still be in
           the text, attached to a different label. See :meth:`labelled_amounts`.
        2. **A number was invented.** An amount in the rewrite that is in no
           section of this report. Models are fluent at adding a plausible
           interest rate or a total that was never computed, and a fabricated
           number is indistinguishable from a real one to the reader.
        3. **A recommendation was negated.** "nên" → "chưa nên", "ưu tiên" →
           "chưa ưu tiên". No amount changes at all; the advice reverses.

        Args:
            text: The model's rewritten answer.

        Returns:
            Failure codes, empty when the rewrite is faithful. The caller falls
            back to :meth:`render`, which is always correct — so a rejected
            rewrite costs latency, never accuracy.
        """
        if not (text or "").strip():
            return ["empty"]

        problems: list[str] = []
        haystack = " ".join(text.lower().split())
        pairs = self.labelled_amounts()
        all_labels = [label for label, _ in pairs]

        for label, amount in pairs:
            if amount not in text:
                problems.append(f"amount_missing:{amount}")
            elif label and not _pair_survives(haystack, label, amount, all_labels):
                problems.append(f"amount_relabelled:{amount}")

        known = {amount for _, amount in pairs}
        for amount in set(_AMOUNT.findall(text or "")):
            if amount not in known:
                problems.append(f"amount_invented:{amount}")

        for phrase, negation in _NEGATION_PAIRS:
            if phrase in haystack and negation in haystack:
                problems.append(f"possible_negation:{negation}")

        return sorted(set(problems))

    def to_payload(self) -> dict:
        """The JSON handed to the response generator."""
        return {
            "danh_gia_hien_trang": self.assessment,
            "van_de_chinh": self.problems,
            "ke_hoach_theo_giai_doan": [
                {"stage": s.order, "title": s.title, "chi_tiet": self.stage_notes.get(s.code, "")}
                for s in self.stages
            ],
            "phan_bo_dong_tien": (
                [
                    {"muc": label, "so_tien": format_vnd(value)}
                    for _, label, value in self.allocation.items()
                ]
                if self.allocation
                else []
            ),
            "gia_dinh": self.assumptions,
            "rui_ro": self.risks,
            "khuyen_nghi_tiep_theo": self.next_actions,
            # Handed to the model so the caveat is phrased naturally rather than
            # bolted on afterwards. The model may reword it; the check in
            # verify_rewrite does not let it drop the numbers it qualifies.
            "luu_y": self.caveats,
            "do_tin_cay": self.confidence,
        }

    def render(self) -> str:
        """Write the advice out deterministically, with no model call."""
        blocks: list[str] = []

        if self.assessment:
            blocks.append(_section("Đánh giá hiện trạng", self.assessment))
        if self.problems:
            blocks.append(_section("Các vấn đề chính", self.problems))

        if self.stages:
            lines: list[str] = []
            for stage in self.stages:
                lines.append(f"**Giai đoạn {stage.order} — {stage.title}**")
                note = self.stage_notes.get(stage.code, "").strip()
                if note:
                    lines.append(note)
            blocks.append("### Kế hoạch theo giai đoạn\n" + "\n".join(lines))

        if self.allocation:
            rows = [
                f"• {label}: {format_vnd(value)}" for _, label, value in self.allocation.items()
            ]
            rows.append(f"• Tổng: {format_vnd(self.allocation.total)}")
            blocks.append("### Phân bổ dòng tiền hàng tháng\n" + "\n".join(rows))

        if self.assumptions:
            blocks.append(_section("Các giả định", self.assumptions))
        if self.risks:
            blocks.append(_section("Rủi ro", self.risks))
        if self.next_actions:
            numbered = [f"{i}. {a}" for i, a in enumerate(self.next_actions, start=1)]
            blocks.append("### Khuyến nghị tiếp theo\n" + "\n".join(numbered))

        # Caveats go LAST and are never omitted. A report that failed review
        # carries the reason it failed all the way to the reader — that is the
        # difference between degrading and pretending.
        if self.caveats:
            blocks.append(_section("Lưu ý", self.caveats))

        return "\n\n".join(blocks)


def _section(title: str, lines: list[str]) -> str:
    return f"### {title}\n" + "\n".join(f"• {line}" for line in lines)


def _assessment(facts: Facts) -> list[str]:
    out: list[str] = []
    if facts.has_income:
        out.append(
            f"Thu nhập {format_vnd(facts.monthly_income)}/tháng"
            + (f", {facts.dependants} người phụ thuộc" if facts.dependants else "")
        )
    if facts.has_expenses:
        out.append(
            f"Chi tiêu {format_vnd(facts.monthly_expense)}/tháng, "
            f"còn dư {format_vnd(facts.disposable_income)}/tháng"
        )
    if facts.has_debts:
        out.append(
            f"Tổng nợ {format_vnd(facts.total_debt)} qua {len(facts.debts)} khoản, "
            f"trả tối thiểu {format_vnd(facts.total_min_payment)}/tháng"
        )
    if facts.has_goal:
        deadline = f" trong {facts.goal_months} tháng" if facts.goal_months else ""
        out.append(f"Mục tiêu tiết kiệm {format_vnd(facts.savings_goal)}{deadline}")
    return out


def _assumptions(facts: Facts, findings: list[rules.Finding]) -> list[str]:
    out = [
        "Thu nhập và chi tiêu giữ nguyên như hiện tại",
        "Chưa tính lạm phát và khả năng tăng lương",
        f"Mức sinh lời kỳ vọng khi đầu tư: {rules.EXPECTED_INVESTMENT_RETURN:.1f}%/năm",
    ]
    if facts.has_expenses:
        months = rules.emergency_fund_months(facts)
        out.append(
            f"Quỹ khẩn cấp mục tiêu: {months} tháng chi phí, và giả định "
            "hiện chưa có khoản dự phòng nào"
        )
    if facts.has_debts:
        out.append("Lãi suất các khoản nợ giữ nguyên trong suốt thời gian trả")
    return out


def _risks(facts: Facts, findings: list[rules.Finding]) -> list[str]:
    out: list[str] = []
    if rules.has(findings, "cash_flow_negative"):
        out.append("Dòng tiền đang âm: bất kỳ chi phí phát sinh nào cũng phải vay thêm")
    if rules.has(findings, "obligations_exceed_income"):
        out.append(
            "Sinh hoạt cộng trả nợ tối thiểu đã vượt thu nhập: nếu không "
            "đàm phán lại được kỳ hạn, dư nợ sẽ tiếp tục tăng"
        )
    if rules.has(findings, "debt_service_ratio_high"):
        out.append("Tỉ lệ trả nợ trên thu nhập cao: mất thu nhập một tháng là lỡ hạn trả nợ")
    if facts.has_debts:
        out.append("Lãi suất tăng sẽ kéo dài thời gian trả nợ so với kế hoạch")
    if not facts.has_expenses:
        out.append("Chưa có số liệu chi tiêu nên phần phân bổ mới chỉ là ước lượng")
    out.append("Kế hoạch dựa trên số liệu người dùng cung cấp; sai số đầu vào sẽ lan sang kết quả")
    return out


def _next_actions(insights: list[Insight], trade_offs: list[TradeOff], plan: Plan) -> list[str]:
    """One ordered to-do list: what the reasoning concluded, most urgent first."""
    actions: list[str] = [i.action for i in insights if i.action]
    for trade in trade_offs:
        chosen = trade.chosen_option
        if chosen:
            actions.append(f"{chosen.title} — {trade.reason}")
    if plan.missing_optional:
        from coach_core.agent.slots import slot_label

        names = ", ".join(slot_label(s) for s in plan.missing_optional[:2])
        actions.append(f"Bổ sung {names} để kế hoạch chính xác hơn")
    return list(dict.fromkeys(actions))


def build(
    facts: Facts,
    findings: list[rules.Finding],
    insights: list[Insight],
    trade_offs: list[TradeOff],
    plan: Plan,
    constraints: ConstraintReport,
    stage_notes: dict[str, str] | None = None,
) -> AdvisoryReport:
    """Assemble the 7 sections from everything the reasoning layers produced.

    Args:
        facts: Layer 1.
        findings: Layer 2.
        insights: Layer 4.
        trade_offs: Layer 5.
        plan: Layer 3, including the stages.
        constraints: Layer 6 — its allocation wins, because it is the checked one.
        stage_notes: Analyst output keyed by stage code.

    Returns:
        An AdvisoryReport ready for Layer 7 to review and Layer 8 to phrase.
    """
    problems = [i.text for i in insights if i.priority <= 1]
    if constraints.repaired:
        problems.append(
            "Kế hoạch ban đầu vượt quá thu nhập nên đã được điều chỉnh lại cho vừa dòng tiền."
        )

    notes = dict(stage_notes or {})
    if any(s.code == "recommend" for s in plan.stages):
        # The closing stage has no analyst behind it — point at section 7 rather
        # than printing a bare heading with nothing underneath.
        notes.setdefault(
            "recommend",
            "Thực hiện theo thứ tự ở phần khuyến nghị bên dưới, rà lại hồ sơ sau mỗi 3 tháng.",
        )

    return AdvisoryReport(
        assessment=_assessment(facts),
        problems=problems,
        stages=list(plan.stages),
        stage_notes=notes,
        allocation=constraints.allocation,
        assumptions=_assumptions(facts, findings),
        risks=_risks(facts, findings),
        next_actions=_next_actions(insights, trade_offs, plan),
    )
