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
from typing import Optional

from ai_finance_coach.agent.money import format_vnd

from . import rules
from .constraints import ConstraintReport
from .facts import Facts
from .insights import Insight
from .planner import Allocation, Plan, Stage
from .tradeoffs import TradeOff

# Amounts appear in the text as "8.000.000đ"; this is how we find them again to
# check the model did not quietly round one.
_AMOUNT = re.compile(r"\d[\d.]*đ")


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
    allocation: Optional[Allocation] = None
    assumptions: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    next_actions: list[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        """Nothing worth sending: no state, no problems, no plan."""
        return not (self.assessment or self.problems or self.stages
                    or self.next_actions or self.allocation)

    def key_amounts(self) -> list[str]:
        """Every money figure the model is forbidden to change.

        Layer 8's output is only accepted when it still contains all of these.
        Rewriting a plan is allowed; rewriting the numbers is not.
        """
        found: list[str] = []
        for line in [*self.assessment, *self.problems, *self.next_actions,
                     *self.stage_notes.values()]:
            found.extend(_AMOUNT.findall(line))
        if self.allocation:
            found.extend(format_vnd(v) for _, _, v in self.allocation.items())
        # Preserve order, drop duplicates.
        return list(dict.fromkeys(found))

    def to_payload(self) -> dict:
        """The JSON handed to the response generator."""
        return {
            "danh_gia_hien_trang": self.assessment,
            "van_de_chinh": self.problems,
            "ke_hoach_theo_giai_doan": [
                {"stage": s.order, "title": s.title,
                 "chi_tiet": self.stage_notes.get(s.code, "")}
                for s in self.stages
            ],
            "phan_bo_dong_tien": (
                [{"muc": label, "so_tien": format_vnd(value)}
                 for _, label, value in self.allocation.items()]
                if self.allocation else []
            ),
            "gia_dinh": self.assumptions,
            "rui_ro": self.risks,
            "khuyen_nghi_tiep_theo": self.next_actions,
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
            rows = [f"• {label}: {format_vnd(value)}"
                    for _, label, value in self.allocation.items()]
            rows.append(f"• Tổng: {format_vnd(self.allocation.total)}")
            blocks.append("### Phân bổ dòng tiền hàng tháng\n" + "\n".join(rows))

        if self.assumptions:
            blocks.append(_section("Các giả định", self.assumptions))
        if self.risks:
            blocks.append(_section("Rủi ro", self.risks))
        if self.next_actions:
            numbered = [f"{i}. {a}" for i, a in enumerate(self.next_actions, start=1)]
            blocks.append("### Khuyến nghị tiếp theo\n" + "\n".join(numbered))

        return "\n\n".join(blocks)


def _section(title: str, lines: list[str]) -> str:
    return f"### {title}\n" + "\n".join(f"• {line}" for line in lines)


def _assessment(facts: Facts) -> list[str]:
    out: list[str] = []
    if facts.has_income:
        out.append(f"Thu nhập {format_vnd(facts.monthly_income)}/tháng"
                   + (f", {facts.dependants} người phụ thuộc" if facts.dependants else ""))
    if facts.has_expenses:
        out.append(f"Chi tiêu {format_vnd(facts.monthly_expense)}/tháng, "
                   f"còn dư {format_vnd(facts.disposable_income)}/tháng")
    if facts.has_debts:
        out.append(f"Tổng nợ {format_vnd(facts.total_debt)} qua {len(facts.debts)} khoản, "
                   f"trả tối thiểu {format_vnd(facts.total_min_payment)}/tháng")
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
        out.append(f"Quỹ khẩn cấp mục tiêu: {months} tháng chi phí, và giả định "
                   "hiện chưa có khoản dự phòng nào")
    if facts.has_debts:
        out.append("Lãi suất các khoản nợ giữ nguyên trong suốt thời gian trả")
    return out


def _risks(facts: Facts, findings: list[rules.Finding]) -> list[str]:
    out: list[str] = []
    if rules.has(findings, "cash_flow_negative"):
        out.append("Dòng tiền đang âm: bất kỳ chi phí phát sinh nào cũng phải vay thêm")
    if rules.has(findings, "obligations_exceed_income"):
        out.append("Sinh hoạt cộng trả nợ tối thiểu đã vượt thu nhập: nếu không "
                   "đàm phán lại được kỳ hạn, dư nợ sẽ tiếp tục tăng")
    if rules.has(findings, "debt_service_ratio_high"):
        out.append("Tỉ lệ trả nợ trên thu nhập cao: mất thu nhập một tháng là lỡ hạn trả nợ")
    if facts.has_debts:
        out.append("Lãi suất tăng sẽ kéo dài thời gian trả nợ so với kế hoạch")
    if not facts.has_expenses:
        out.append("Chưa có số liệu chi tiêu nên phần phân bổ mới chỉ là ước lượng")
    out.append("Kế hoạch dựa trên số liệu người dùng cung cấp; sai số đầu vào sẽ lan sang kết quả")
    return out


def _next_actions(insights: list[Insight], trade_offs: list[TradeOff],
                  plan: Plan) -> list[str]:
    """One ordered to-do list: what the reasoning concluded, most urgent first."""
    actions: list[str] = [i.action for i in insights if i.action]
    for trade in trade_offs:
        chosen = trade.chosen_option
        if chosen:
            actions.append(f"{chosen.title} — {trade.reason}")
    if plan.missing_optional:
        from ai_finance_coach.agent.slots import slot_label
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
    stage_notes: Optional[dict[str, str]] = None,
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
        notes.setdefault("recommend",
                         "Thực hiện theo thứ tự ở phần khuyến nghị bên dưới, "
                         "rà lại hồ sơ sau mỗi 3 tháng.")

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
