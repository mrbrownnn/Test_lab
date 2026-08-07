"""Layer 7 — Reflection: the checklist run before anything is sent.

Eight questions, asked of the finished reasoning rather than of the model:

    □ Đã trả lời đúng mục tiêu?
    □ Có bỏ sót dữ liệu người dùng?
    □ Có mâu thuẫn số liệu?
    □ Có vi phạm business rule?
    □ Có timeline?
    □ Có ưu tiên hành động?
    □ Có recommendation?
    □ Có giải thích lý do?

Any FALSE sends the turn back to the planner. Not-applicable is a third state and
is not a failure: a user who has told us their income and nothing else cannot get
a staged timeline, and demanding one would loop forever while they wait.

This is a different check from ``agent/reflection.py``. That one asks "did this
conversation go anywhere?" — whether the bot asked for something it already knew,
or promised without doing. This one asks "is this ADVICE sound?" Both run, and
they catch different failures.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import rules
from .constraints import ConstraintReport, check
from .facts import Facts
from .insights import Insight
from .planner import ASK_USER, Plan
from .report import AdvisoryReport
from .tradeoffs import TradeOff


@dataclass(frozen=True)
class Check:
    """One checklist item.

    Attributes:
        name: Stable identifier, safe to log.
        ok: True passed, False failed, None not applicable to this turn.
        detail: Why it failed, for the planner's next attempt.
    """

    name: str
    ok: bool | None
    detail: str = ""


@dataclass
class Review:
    """The outcome of the checklist.

    Attributes:
        checks: Every item, in checklist order.
    """

    checks: list[Check] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not any(c.ok is False for c in self.checks)

    @property
    def failed(self) -> list[str]:
        return [c.name for c in self.checks if c.ok is False]

    @property
    def hint(self) -> str:
        """One line for the planner explaining what to fix."""
        return " ".join(c.detail for c in self.checks if c.ok is False and c.detail)

    def as_log_fields(self) -> dict:
        return {"review_passed": self.passed, "review_failed": self.failed}


def _answered_goal(plan: Plan, report: AdvisoryReport) -> Check:
    if plan.decision == ASK_USER:
        # Asking is a legitimate ending when a required slot really is missing.
        return Check("answered_goal", None, "")
    if report.is_empty:
        return Check(
            "answered_goal", False, "Chưa tạo ra nội dung tư vấn nào cho mục tiêu của người dùng."
        )
    return Check("answered_goal", True)


def _used_user_data(facts: Facts, report: AdvisoryReport) -> Check:
    supplied = sum([facts.has_income, facts.has_expenses, facts.has_debts, facts.has_goal])
    if supplied == 0:
        return Check("used_user_data", None)
    if len(report.assessment) < supplied:
        return Check(
            "used_user_data",
            False,
            "Phần đánh giá hiện trạng chưa nhắc tới đủ dữ liệu người dùng đã cung cấp.",
        )
    return Check("used_user_data", True)


def _no_contradiction(facts: Facts, report: AdvisoryReport, findings: list[rules.Finding]) -> Check:
    """The numbers must add up — but only where adding up is possible.

    Two violations are expected rather than wrong:

    * ``investing_before_emergency_fund`` is a sequencing preference, not arithmetic.
    * ``minimum_payment_not_covered`` when ``obligations_exceed_income`` already
      fired. Living costs and minimum payments are both floors; when they alone
      exceed income, every allocation breaks one of them. Reporting that honestly
      is the advice. Treating it as a planning defect would retry forever while
      the user waits for an answer we already have.
    """
    if report.allocation is None:
        return Check("no_contradiction", None)

    expected = {"investing_before_emergency_fund"}
    if rules.has(findings, "obligations_exceed_income"):
        expected.add("minimum_payment_not_covered")
    if rules.has(findings, "cash_flow_negative"):
        # Income below living costs: the allocation can only show what the income
        # covers, so it is under-funded by definition. That IS the finding.
        expected.add("living_not_covered")
        expected.add("minimum_payment_not_covered")

    verdict = check(report.allocation, facts)
    blocking = [c for c in verdict.codes if c not in expected]
    if blocking:
        return Check(
            "no_contradiction",
            False,
            "Phân bổ dòng tiền không khớp với thu nhập: " + ", ".join(blocking),
        )
    return Check("no_contradiction", True)


def _no_rule_violation(
    findings: list[rules.Finding], insights: list[Insight], report: AdvisoryReport
) -> Check:
    critical = {f.code for f in findings if f.severity == rules.CRITICAL}
    if not critical:
        return Check("no_rule_violation", None)
    addressed = {i.code for i in insights}
    missing = critical - addressed
    if missing:
        return Check(
            "no_rule_violation",
            False,
            "Chưa xử lý cảnh báo nghiệp vụ: " + ", ".join(sorted(missing)),
        )
    if not report.problems:
        return Check(
            "no_rule_violation",
            False,
            "Có cảnh báo nghiệp vụ nghiêm trọng nhưng phần vấn đề chính lại rỗng.",
        )
    return Check("no_rule_violation", True)


def _has_timeline(plan: Plan, report: AdvisoryReport) -> Check:
    if plan.decision == ASK_USER or not plan.tools:
        return Check("has_timeline", None)
    if not report.stages:
        return Check("has_timeline", False, "Kế hoạch chưa được chia theo giai đoạn.")
    return Check("has_timeline", True)


def _has_recommendation(report: AdvisoryReport, plan: Plan) -> Check:
    if plan.decision == ASK_USER:
        return Check("has_recommendation", None)
    if not report.next_actions:
        return Check(
            "has_recommendation", False, "Chưa có khuyến nghị hành động nào cho người dùng."
        )
    return Check("has_recommendation", True)


def _has_priority(report: AdvisoryReport, insights: list[Insight], plan: Plan) -> Check:
    if plan.decision == ASK_USER or not report.next_actions:
        return Check("has_priority", None)
    urgent = [i for i in insights if i.priority == 0 and i.action]
    if urgent and report.next_actions[0] != urgent[0].action:
        return Check("has_priority", False, "Khuyến nghị quan trọng nhất chưa được đặt lên đầu.")
    return Check("has_priority", True)


def _has_explanation(
    report: AdvisoryReport, insights: list[Insight], trade_offs: list[TradeOff], plan: Plan
) -> Check:
    """Every recommendation has to come with its reasoning.

    Explanation means insights or weighed trade-offs, not merely a problems list.
    A user in good financial shape has no problems to list, and demanding one
    would push the advice into inventing a worry to justify itself.
    """
    if plan.decision == ASK_USER:
        return Check("has_explanation", None)
    if not (insights or trade_offs):
        # Nothing was concluded, so there is nothing to justify. A profile holding
        # only an income figure triggers no rule; demanding an explanation here
        # would loop while the honest answer is "tell me more and I can say more".
        return Check("has_explanation", None)
    if not report.assumptions:
        return Check("has_explanation", False, "Chưa nêu các giả định mà kế hoạch dựa vào.")
    return Check("has_explanation", True)


def review(
    facts: Facts,
    findings: list[rules.Finding],
    insights: list[Insight],
    trade_offs: list[TradeOff],
    plan: Plan,
    constraints: ConstraintReport,
    report: AdvisoryReport,
) -> Review:
    """Run the full checklist.

    Returns:
        A Review. ``passed`` is False when at least one applicable item failed,
        and ``hint`` says what the next planning attempt has to fix.
    """
    return Review(
        checks=[
            _answered_goal(plan, report),
            _used_user_data(facts, report),
            _no_contradiction(facts, report, findings),
            _no_rule_violation(findings, insights, report),
            _has_timeline(plan, report),
            _has_priority(report, insights, plan),
            _has_recommendation(report, plan),
            _has_explanation(report, insights, trade_offs, plan),
        ]
    )
