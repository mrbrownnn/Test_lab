"""The reasoning engine — runs the layers in order, in two phases.

Two phases, because the tools sit in the middle of the pipeline:

    phase 1   facts → rules → planner            BEFORE the tools run
              ↓
              (orchestrator executes the plan's tools)
              ↓
    phase 2   facts → insights → trade-offs      AFTER the tools run
              → allocation → constraints
              → report → review

Facts are collected twice on purpose. The tool results land in the session, so
the second read sees strictly more than the first, and the advice is built from
the fuller picture rather than from what was known before the work started.

THE SELF-CORRECTION LOOP

When Layer 7 rejects the report, the engine does not shrug and send it anyway,
and it does not ask the model to try harder. It applies the fix the checklist
implies — repair the allocation, promote the ignored warning, reorder the
actions — and reviews once more. One retry, deterministic, always terminates.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from . import constraints as constraint_layer
from . import insights as insight_layer
from . import rules as rule_layer
from . import tradeoffs as tradeoff_layer
from .facts import Facts, collect
from .planner import Plan, build, build_allocation
from .report import AdvisoryReport, build as build_report
from .review import Review, review as run_review

MAX_REVIEW_ATTEMPTS = 2


@dataclass
class PlanningResult:
    """Phase 1 output: what is known and what will be done about it."""

    facts: Facts
    findings: list[rule_layer.Finding] = field(default_factory=list)
    plan: Plan = field(default_factory=Plan)

    def as_log_fields(self) -> dict:
        return {**self.facts.as_log_fields(),
                "findings": rule_layer.codes(self.findings),
                **self.plan.as_log_fields()}


@dataclass
class ReasoningResult:
    """Phase 2 output: the finished advice, checked and ready to phrase."""

    facts: Facts
    findings: list[rule_layer.Finding] = field(default_factory=list)
    plan: Plan = field(default_factory=Plan)
    insights: list[insight_layer.Insight] = field(default_factory=list)
    trade_offs: list[tradeoff_layer.TradeOff] = field(default_factory=list)
    constraints: constraint_layer.ConstraintReport = field(
        default_factory=constraint_layer.ConstraintReport)
    report: AdvisoryReport = field(default_factory=AdvisoryReport)
    review: Review = field(default_factory=Review)
    attempts: int = 1

    @property
    def has_advice(self) -> bool:
        return not self.report.is_empty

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
        }


def plan_turn(
    session: Mapping[str, Any],
    goal: Optional[str],
    llm_tools: Optional[list[str]] = None,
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
    plan = build(goal, facts, dict(session.get("profile") or {}),
                 findings=findings, llm_tools=llm_tools,
                 llm_wants_to_ask=llm_wants_to_ask)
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
        report.problems = [i.text for i in insights if i.priority == 0] or \
                          [i.text for i in insights]

    if "has_priority" in failed:
        urgent = [i.action for i in insights if i.priority == 0 and i.action]
        if urgent:
            rest = [a for a in report.next_actions if a not in urgent]
            report.next_actions = urgent + rest

    return report, constraints


def conclude_turn(
    session: Mapping[str, Any],
    plan: Plan,
    findings: Optional[list[rule_layer.Finding]] = None,
    stage_notes: Optional[dict[str, str]] = None,
) -> ReasoningResult:
    """Phase 2 — Layers 4 to 7. Runs after the tools have written their results.

    Args:
        session: The session dict, now containing tool results.
        plan: The plan from phase 1.
        findings: Phase 1 findings; recomputed against the fresh facts if omitted.
        stage_notes: Analyst summaries keyed by stage code.

    Returns:
        A ReasoningResult. ``review.passed`` is False only when a second, corrected
        attempt still did not satisfy the checklist — at that point the report is
        still returned, because partial advice with a logged failure beats silence.
    """
    facts = collect(session)
    findings = rule_layer.evaluate(facts) if findings is None else findings

    insights = insight_layer.derive(facts, findings)
    trade_offs = tradeoff_layer.analyse(facts, findings)

    allocation = plan.allocation or build_allocation(facts, findings)
    constraints = constraint_layer.repair(allocation, facts)

    report = build_report(facts, findings, insights, trade_offs, plan,
                          constraints, stage_notes)
    review = run_review(facts, findings, insights, trade_offs, plan,
                        constraints, report)

    attempts = 1
    while not review.passed and attempts < MAX_REVIEW_ATTEMPTS:
        attempts += 1
        report, constraints = _apply_review_fixes(
            review, facts, insights, report, constraints)
        review = run_review(facts, findings, insights, trade_offs, plan,
                            constraints, report)

    return ReasoningResult(
        facts=facts, findings=findings, plan=plan, insights=insights,
        trade_offs=trade_offs, constraints=constraints, report=report,
        review=review, attempts=attempts,
    )


def run(
    session: Mapping[str, Any],
    goal: Optional[str],
    llm_tools: Optional[list[str]] = None,
    stage_notes: Optional[dict[str, str]] = None,
) -> ReasoningResult:
    """Run both phases back to back, with no tools in between.

    Useful for tests and for turns where nothing needs calling: the reasoning is
    identical, it just sees fewer facts.
    """
    phase1 = plan_turn(session, goal, llm_tools=llm_tools)
    return conclude_turn(session, phase1.plan, findings=phase1.findings,
                         stage_notes=stage_notes)
