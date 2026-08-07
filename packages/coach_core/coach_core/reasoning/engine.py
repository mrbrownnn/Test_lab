"""The reasoning engine — runs the layers in order, in two phases.

Two phases, because the tools sit in the middle of the pipeline:

    phase 1   facts → rules → planner            BEFORE the tools run
              ↓
              (orchestrator executes the plan's tools)
              ↓
    phase 2   facts → rules → insights → trade-offs   AFTER the tools run
              → allocation → constraints
              → report → review

Facts AND rules both run twice, on purpose. The tool results land in the session
between the phases, so the second read sees strictly more than the first. Running
facts twice while reusing phase 1's findings — an earlier shape of this module —
feeds fresh facts into stale conclusions: a debt-to-income rule evaluated before
the debt analyst ran saw no debts, and every layer downstream inherits that.
:func:`_finding_drift` records what changed between the two evaluations, because
a finding that vanishes means an earlier decision rested on a premise that no
longer holds.

THE SELF-CORRECTION LOOP

When Layer 7 rejects the report, the engine does not ask the model to try harder.
It applies the fix the checklist implies — repair the allocation, promote the
ignored warning, reorder the actions — and reviews once more. One retry,
deterministic, always terminates.

WHEN THE SECOND REVIEW ALSO FAILS

The report does not go out as if nothing happened. Failures are split: checks
about whether the arithmetic holds (:data:`FATAL_CHECKS`) cause the concrete plan
to be withheld and the reason stated; presentation failures downgrade confidence
and attach a caveat. Both paths carry something visible to the reader. A plan
that does not add up is worse than no plan, because a user can act on it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from . import constraints as constraint_layer
from . import insights as insight_layer
from . import rules as rule_layer
from . import tradeoffs as tradeoff_layer
from .facts import Facts, collect
from .planner import Plan, build, build_allocation
from .report import AdvisoryReport
from .report import build as build_report
from .review import Review
from .review import review as run_review

MAX_REVIEW_ATTEMPTS = 2


@dataclass
class PlanningResult:
    """Phase 1 output: what is known and what will be done about it."""

    facts: Facts
    findings: list[rule_layer.Finding] = field(default_factory=list)
    plan: Plan = field(default_factory=Plan)

    def as_log_fields(self) -> dict:
        return {
            **self.facts.as_log_fields(),
            "findings": rule_layer.codes(self.findings),
            **self.plan.as_log_fields(),
        }


@dataclass
class ReasoningResult:
    """Phase 2 output: the finished advice, checked and ready to phrase."""

    facts: Facts
    findings: list[rule_layer.Finding] = field(default_factory=list)
    plan: Plan = field(default_factory=Plan)
    insights: list[insight_layer.Insight] = field(default_factory=list)
    trade_offs: list[tradeoff_layer.TradeOff] = field(default_factory=list)
    constraints: constraint_layer.ConstraintReport = field(
        default_factory=constraint_layer.ConstraintReport
    )
    report: AdvisoryReport = field(default_factory=AdvisoryReport)
    review: Review = field(default_factory=Review)
    attempts: int = 1
    finding_drift: dict[str, list[str]] = field(
        default_factory=lambda: {"appeared": [], "disappeared": []}
    )

    @property
    def has_advice(self) -> bool:
        return not self.report.is_empty

    @property
    def degraded(self) -> bool:
        """Did the checklist force the report to hold something back?"""
        return bool(self.report.unverified_checks) or self.report.confidence != "high"

    def as_log_fields(self) -> dict:
        """Everything a log needs and nothing a log must not have.

        Codes, counts and booleans only. No sentence from this pipeline ever
        reaches stdout — they all carry amounts.
        """
        return {
            **self.facts.as_log_fields(),
            "findings": rule_layer.codes(self.findings),
            **self.plan.as_log_fields(),
            "insights": insight_layer.codes(self.insights),
            "tradeoffs": tradeoff_layer.codes(self.trade_offs),
            **self.constraints.as_log_fields(),
            **self.review.as_log_fields(),
            "reasoning_attempts": self.attempts,
            "confidence": self.report.confidence,
            "unverified_checks": self.report.unverified_checks,
            "findings_appeared": self.finding_drift["appeared"],
            "findings_disappeared": self.finding_drift["disappeared"],
        }


def plan_turn(
    session: Mapping[str, Any],
    goal: str | None,
    llm_tools: Sequence[str] | None = None,
    llm_wants_to_ask: bool = False,
) -> PlanningResult:
    """Phase 1 — Layers 1 to 3. Runs before any tool.

    Args:
        session: The session dict.
        goal: The active workflow, or None for plain conversation.
        llm_tools: The router's proposed tool list, treated as a hint.
        llm_wants_to_ask: Whether the router wanted to ask for more data.

    Returns:
        A PlanningResult whose ``plan.tools`` is what the orchestrator should run.
    """
    facts = collect(session)
    findings = rule_layer.evaluate(facts)
    plan = build(
        goal,
        facts,
        dict(session.get("profile") or {}),
        findings=findings,
        llm_tools=llm_tools,
        llm_wants_to_ask=llm_wants_to_ask,
    )
    return PlanningResult(facts=facts, findings=findings, plan=plan)


def _apply_review_fixes(
    review: Review,
    facts: Facts,
    insights: list[insight_layer.Insight],
    report: AdvisoryReport,
    constraints: constraint_layer.ConstraintReport,
) -> tuple[AdvisoryReport, constraint_layer.ConstraintReport]:
    """Apply the correction each failed check implies. Deterministic, no model call."""
    failed = set(review.failed)

    if "no_contradiction" in failed:
        constraints = constraint_layer.repair(report.allocation, facts)
        report.allocation = constraints.allocation

    if "no_rule_violation" in failed and not report.problems:
        # A critical rule fired but nothing surfaced it. Promote it.
        report.problems = [i.text for i in insights if i.priority == 0] or [
            i.text for i in insights
        ]

    if "has_priority" in failed:
        urgent = [i.action for i in insights if i.priority == 0 and i.action]
        if urgent:
            rest = [a for a in report.next_actions if a not in urgent]
            report.next_actions = urgent + rest

    return report, constraints


def _finding_drift(
    before: list[rule_layer.Finding] | None,
    after: list[rule_layer.Finding],
) -> dict[str, list[str]]:
    """What the tools changed about the rule picture.

    Returns:
        ``{"appeared": [...], "disappeared": [...]}`` of finding codes.

    Why record it rather than just recomputing silently: a finding that
    disappears between the phases means an earlier decision — including which
    tools to run — was made on a premise that no longer holds. That is not
    necessarily wrong, but it is exactly the class of thing you want in the log
    before a user asks why the advice changed shape mid-turn.
    """
    if before is None:
        return {"appeared": [], "disappeared": []}
    old, new = set(rule_layer.codes(before)), set(rule_layer.codes(after))
    return {
        "appeared": sorted(new - old),
        "disappeared": sorted(old - new),
    }


def conclude_turn(
    session: Mapping[str, Any],
    plan: Plan,
    prior_findings: list[rule_layer.Finding] | None = None,
    stage_notes: dict[str, str] | None = None,
) -> ReasoningResult:
    """Phase 2 — Layers 4 to 7. Runs after the tools have written their results.

    Args:
        session: The session dict, now containing tool results.
        plan: The plan from phase 1.
        prior_findings: What phase 1 concluded, for drift detection only. The
            findings actually used are always recomputed here.
        stage_notes: Analyst summaries keyed by stage code.

    Returns:
        A ReasoningResult. ``review.passed`` is False only when a second,
        corrected attempt still failed the checklist; see ``report.confidence``
        for what is then done about it.
    """
    facts = collect(session)

    # Rules run AGAIN, against the facts as they are now.
    #
    # This is the whole reason facts are collected twice. The tool results landed
    # in the session between the phases, so phase 1's findings were computed
    # against a strictly smaller picture — a debt-to-income rule evaluated before
    # the debt analyst ran saw no debts. Reusing them here consumes fresh facts
    # with stale conclusions, silently, and every layer downstream inherits it.
    findings = rule_layer.evaluate(facts)
    drift = _finding_drift(prior_findings, findings)

    insights = insight_layer.derive(facts, findings)
    trade_offs = tradeoff_layer.analyse(facts, findings)

    allocation = plan.allocation or build_allocation(facts, findings)
    constraints = constraint_layer.repair(allocation, facts)

    report = build_report(facts, findings, insights, trade_offs, plan, constraints, stage_notes)
    review = run_review(facts, findings, insights, trade_offs, plan, constraints, report)

    attempts = 1
    while not review.passed and attempts < MAX_REVIEW_ATTEMPTS:
        attempts += 1
        report, constraints = _apply_review_fixes(review, facts, insights, report, constraints)
        review = run_review(facts, findings, insights, trade_offs, plan, constraints, report)

    # ── What happens when the checklist still says no ────────────────────
    # An earlier revision returned the report anyway and logged the failure,
    # on the reasoning that partial advice beats silence. That is defensible for
    # a cosmetic check and indefensible for an arithmetic one: it creates a path
    # by which a report KNOWN to be internally inconsistent reaches somebody
    # asking about their own money, with nothing in the answer to say so.
    #
    # So the failure is classified rather than ignored. Checks about whether the
    # numbers hold together are fatal — the report degrades to the parts that
    # survive scrutiny and says plainly what it could not work out. Checks about
    # presentation downgrade confidence and are surfaced as a caveat.
    if not review.passed:
        report = _degrade(report, review)

    return ReasoningResult(
        facts=facts,
        findings=findings,
        plan=plan,
        insights=insights,
        trade_offs=trade_offs,
        constraints=constraints,
        report=report,
        review=review,
        attempts=attempts,
        finding_drift=drift,
    )


# Checks whose failure means the arithmetic does not hold. A report failing one
# of these is not "a bit rough" — parts of it are wrong.
FATAL_CHECKS = frozenset({"no_contradiction", "allocation_balances", "no_rule_violation"})


def _degrade(report: AdvisoryReport, review: Review) -> AdvisoryReport:
    """Strip what the checklist could not vouch for and mark the rest.

    Args:
        report: The report that failed review twice.
        review: The failing review, whose ``failed`` codes decide how far to strip.

    Returns:
        A report that is honest about its own limits. When an arithmetic check
        failed, the concrete plan is withheld entirely: a cash-flow allocation
        that does not balance is worse than no allocation, because the user can
        act on it.
    """
    fatal = sorted(FATAL_CHECKS.intersection(review.failed))
    report.confidence = "low" if fatal else "medium"
    report.caveats = [
        *report.caveats,
        "Mình chưa kiểm chứng được đầy đủ phần này, nên hãy xem như gợi ý tham "
        "khảo chứ chưa phải kế hoạch chốt.",
    ]
    if fatal:
        # Withhold the numbers, keep the diagnosis. "Here is what I see, but I
        # could not make the plan add up, so I am not giving you one" is a
        # legitimate answer. A plan that does not add up is not.
        report.allocation = None
        report.next_actions = []
        report.unverified_checks = fatal
        report.caveats.append(
            "Các con số phân bổ chưa khớp nhau nên mình tạm chưa đưa ra kế hoạch "
            "cụ thể. Bổ sung thêm thông tin thu nhập/chi tiêu để mình tính lại nhé."
        )
    return report


def run(
    session: Mapping[str, Any],
    goal: str | None,
    llm_tools: Sequence[str] | None = None,
    stage_notes: dict[str, str] | None = None,
) -> ReasoningResult:
    """Run both phases back to back, with no tools in between.

    Useful for tests and for turns where nothing needs calling: the reasoning is
    identical, it just sees fewer facts.
    """
    phase1 = plan_turn(session, goal, llm_tools=llm_tools)
    return conclude_turn(
        session, phase1.plan, prior_findings=phase1.findings, stage_notes=stage_notes
    )
