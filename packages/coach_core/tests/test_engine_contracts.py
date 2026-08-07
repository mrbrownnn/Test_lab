"""Contracts the reasoning engine must not quietly break.

Each test here pins a specific defect that was live in an earlier revision and
was invisible from the outside: the output still looked like a complete, checked
piece of financial advice.
"""

from __future__ import annotations

import pytest
from coach_core.reasoning import engine, rules
from coach_core.reasoning.report import AdvisoryReport
from coach_core.reasoning.review import Check, Review


def profile(**overrides) -> dict:
    base = {
        "monthly_income": 0,
        "dependants": 0,
        "expenses": {},
        "debts": [],
        "savings_goal": 0,
        "goal_months": 0,
    }
    base.update(overrides)
    return base


class TestRulesRunAgainInPhaseTwo:
    """Phase 2 must evaluate rules against the facts as they are NOW.

    The tools run between the phases and write into the session, so phase 1's
    findings were computed against a strictly smaller picture. Reusing them feeds
    fresh facts into stale conclusions — silently, all the way to the answer.
    """

    def test_prior_findings_are_not_used_as_the_findings(self):
        session = {"profile": profile(monthly_income=20_000_000)}
        # A deliberately bogus prior finding. If phase 2 reuses what it is given
        # instead of recomputing, this code survives into the result.
        bogus = rules.evaluate(engine.collect({"profile": profile()}))

        result = engine.conclude_turn(session, engine.Plan(), prior_findings=bogus)

        assert "IMPOSSIBLE_CODE" not in rules.codes(result.findings)
        recomputed = rules.evaluate(engine.collect(session))
        assert rules.codes(result.findings) == rules.codes(recomputed)

    def test_drift_between_phases_is_recorded(self):
        thin = {"profile": profile()}
        rich = {"profile": profile(monthly_income=20_000_000, expenses={"Nhà": 5_000_000})}
        before = rules.evaluate(engine.collect(thin))

        result = engine.conclude_turn(rich, engine.Plan(), prior_findings=before)
        drift = result.finding_drift

        assert set(drift) == {"appeared", "disappeared"}
        # The point is that drift is observable at all, not which codes move.
        assert isinstance(drift["appeared"], list)

    def test_no_prior_findings_reports_no_drift(self):
        result = engine.conclude_turn({"profile": profile()}, engine.Plan())
        assert result.finding_drift == {"appeared": [], "disappeared": []}

    def test_drift_reaches_the_log_fields(self):
        fields = engine.conclude_turn({"profile": profile()}, engine.Plan()).as_log_fields()
        assert "findings_appeared" in fields
        assert "findings_disappeared" in fields


class TestDegradeOnReviewFailure:
    """A report that fails the checklist twice must not go out unmarked."""

    def test_arithmetic_failure_withholds_the_plan(self):
        report = AdvisoryReport(
            assessment=["Thu nhập 20.000.000đ/tháng"],
            next_actions=["Trả nợ 5.000.000đ"],
        )
        review = Review(checks=[Check(name="no_contradiction", ok=False, detail="")])

        degraded = engine._degrade(report, review)

        assert degraded.allocation is None, "an allocation that does not balance was still sent"
        assert degraded.next_actions == [], "actions built on bad arithmetic survived"
        assert degraded.confidence == "low"
        assert degraded.unverified_checks == ["no_contradiction"]
        assert degraded.caveats, "the user was given no signal that this is unverified"

    def test_diagnosis_survives_even_when_the_plan_does_not(self):
        # "Here is what I see, but I could not make the plan add up" is a
        # legitimate answer. Silence is not, and neither is a broken plan.
        report = AdvisoryReport(
            assessment=["Thu nhập 20.000.000đ/tháng"],
            problems=["Chi tiêu vượt thu nhập"],
        )
        degraded = engine._degrade(
            report, Review(checks=[Check(name="no_contradiction", ok=False, detail="")])
        )

        assert degraded.assessment
        assert degraded.problems

    def test_presentation_failure_keeps_the_plan_but_lowers_confidence(self):
        report = AdvisoryReport(next_actions=["Trả nợ 5.000.000đ"])
        review = Review(checks=[Check(name="has_priority", ok=False, detail="")])

        degraded = engine._degrade(report, review)

        assert degraded.next_actions, "a cosmetic failure should not withhold advice"
        assert degraded.confidence == "medium"
        assert degraded.unverified_checks == []
        assert degraded.caveats

    def test_caveats_are_rendered_to_the_user(self):
        report = engine._degrade(
            AdvisoryReport(assessment=["Thu nhập 20.000.000đ/tháng"]),
            Review(checks=[Check(name="has_priority", ok=False, detail="")]),
        )
        assert "Lưu ý" in report.render()

    def test_caveats_reach_the_layer_8_payload(self):
        report = engine._degrade(
            AdvisoryReport(assessment=["x"]),
            Review(checks=[Check(name="has_priority", ok=False, detail="")]),
        )
        payload = report.to_payload()
        assert payload["luu_y"]
        assert payload["do_tin_cay"] == "medium"

    @pytest.mark.parametrize("check", sorted(engine.FATAL_CHECKS))
    def test_every_fatal_check_withholds_the_plan(self, check):
        report = AdvisoryReport(next_actions=["Trả nợ 5.000.000đ"])
        degraded = engine._degrade(report, Review(checks=[Check(name=check, ok=False, detail="")]))
        assert degraded.next_actions == []
        assert degraded.confidence == "low"


class TestDegradedFlag:
    def test_clean_result_is_not_degraded(self):
        result = engine.conclude_turn({"profile": profile()}, engine.Plan())
        if result.review.passed:
            assert not result.degraded
