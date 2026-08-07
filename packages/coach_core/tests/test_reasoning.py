"""Reasoning layer — regression tests for the PROVIDED code.

No rubric points attached: this is not a student TODO.

Not one test here calls a model, and none of them can. That is the point of the
layer: business rules, feasibility and arithmetic are ordinary Python, so they
are checkable the same way any other function is — instantly, offline, and with
the same answer every run.
"""

from __future__ import annotations

import json

import pytest
from coach_core.reasoning import (
    constraints,
    engine,
    facts,
    insights,
    planner,
    report,
    rules,
    tradeoffs,
)
from coach_core.reasoning import review as review_layer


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


def session(**overrides) -> dict:
    return {"profile": profile(**overrides)}


# The scenario from the design document, used across several tests below.
SPEC_CASE = dict(
    monthly_income=20_000_000,
    expenses={"Sinh hoạt": 12_000_000},
    debts=[{"name": "Vay", "amount": 300_000_000, "interest_rate": 8.0, "min_payment": 9_000_000}],
    savings_goal=1_000_000_000,
    goal_months=100,
)


# ═══════════════════════════════════════════════════════════════════════════
# Layer 1 — Facts
# ═══════════════════════════════════════════════════════════════════════════
def test_facts_aggregate_without_interpreting():
    f = facts.collect(
        session(monthly_income=20_000_000, expenses={"Nhà": 8_000_000, "Ăn": 4_000_000})
    )
    assert f.monthly_expense == 12_000_000
    assert f.disposable_income == 8_000_000


def test_missing_minimum_payment_falls_back_to_interest():
    """A debt with no stated minimum still has a floor: the interest it accrues.

    Treating it as 0 would make the surplus look larger than it is, and every
    downstream number inherits that error.
    """
    f = facts.collect(
        session(
            debts=[
                {"name": "Vay", "amount": 120_000_000, "interest_rate": 10.0, "min_payment": None},
            ]
        )
    )
    assert f.total_min_payment == pytest.approx(1_000_000)  # 120tr * 10% / 12


def test_malformed_profile_does_not_raise():
    f = facts.collect(
        {
            "profile": {
                "monthly_income": "không phải số",
                "expenses": {"Ăn": None},
                "debts": ["rác", None],
            }
        }
    )
    assert f.monthly_income == 0.0
    assert f.debts == ()


def test_facts_log_fields_carry_no_amounts():
    """Everything in this pipeline is somebody's real money. Logs get counts."""
    f = facts.collect(session(**SPEC_CASE))
    dumped = json.dumps(f.as_log_fields(), ensure_ascii=False)
    for amount in ("20000000", "12000000", "300000000", "1000000000"):
        assert amount not in dumped


# ═══════════════════════════════════════════════════════════════════════════
# Layer 2 — Knowledge rules
# ═══════════════════════════════════════════════════════════════════════════
def test_cash_flow_negative_fires_when_spending_exceeds_income():
    found = rules.evaluate(
        facts.collect(session(monthly_income=10_000_000, expenses={"Sinh hoạt": 14_000_000}))
    )
    assert rules.has(found, "cash_flow_negative")


def test_debt_service_ratio_limit():
    over = rules.evaluate(
        facts.collect(
            session(
                monthly_income=20_000_000,
                debts=[
                    {
                        "name": "A",
                        "amount": 100_000_000,
                        "interest_rate": 5.0,
                        "min_payment": 9_000_000,
                    }
                ],
            )
        )
    )
    assert rules.has(over, "debt_service_ratio_high")  # 45% > 40%

    under = rules.evaluate(
        facts.collect(
            session(
                monthly_income=20_000_000,
                debts=[
                    {
                        "name": "A",
                        "amount": 100_000_000,
                        "interest_rate": 5.0,
                        "min_payment": 4_000_000,
                    }
                ],
            )
        )
    )
    assert not rules.has(under, "debt_service_ratio_high")  # 20%


def test_debt_before_investing_only_above_expected_return():
    expensive = rules.evaluate(
        facts.collect(
            session(
                monthly_income=20_000_000,
                debts=[
                    {
                        "name": "Thẻ",
                        "amount": 10_000_000,
                        "interest_rate": 24.0,
                        "min_payment": 500_000,
                    }
                ],
            )
        )
    )
    assert rules.has(expensive, "debt_before_investing")

    cheap = rules.evaluate(
        facts.collect(
            session(
                monthly_income=20_000_000,
                debts=[
                    {
                        "name": "Nhà",
                        "amount": 10_000_000,
                        "interest_rate": 4.0,
                        "min_payment": 500_000,
                    }
                ],
            )
        )
    )
    assert not rules.has(cheap, "debt_before_investing")


def test_emergency_fund_grows_with_dependants():
    alone = facts.collect(session(expenses={"Sinh hoạt": 10_000_000}))
    family = facts.collect(session(expenses={"Sinh hoạt": 10_000_000}, dependants=2))
    assert rules.emergency_fund_months(alone) == 3
    assert rules.emergency_fund_months(family) == 5
    # Capped: a very large household does not need an unbounded runway.
    huge = facts.collect(session(expenses={"Sinh hoạt": 10_000_000}, dependants=9))
    assert rules.emergency_fund_months(huge) == rules.EMERGENCY_FUND_MONTHS_MAX


def test_savings_goal_feasibility():
    tight = rules.evaluate(facts.collect(session(**SPEC_CASE)))
    assert rules.has(tight, "savings_goal_infeasible")

    roomy = rules.evaluate(
        facts.collect(
            session(
                monthly_income=30_000_000,
                expenses={"Sinh hoạt": 12_000_000},
                savings_goal=100_000_000,
                goal_months=24,
            )
        )
    )
    assert rules.has(roomy, "savings_goal_feasible")


def test_findings_are_sorted_by_severity():
    found = rules.evaluate(facts.collect(session(**SPEC_CASE)))
    severities = [f.severity for f in found]
    assert severities == sorted(
        severities, key=lambda s: {"critical": 0, "warning": 1, "info": 2}[s]
    )


# ═══════════════════════════════════════════════════════════════════════════
# Layer 3 — Planner
# ═══════════════════════════════════════════════════════════════════════════
def test_planner_asks_only_when_a_required_slot_is_missing():
    empty = profile()
    blocked = planner.build("savings", facts.collect({"profile": empty}), empty)
    assert blocked.decision == planner.ASK_USER
    assert blocked.missing_required == ["monthly_income"]
    assert blocked.tools == []

    ready = profile(monthly_income=20_000_000)
    go = planner.build("savings", facts.collect({"profile": ready}), ready)
    assert go.decision == planner.RESPOND
    assert go.tools == ["savings"]


def test_planner_overrules_the_model_asking_for_known_data():
    """The router wanting more is a hint. Asking for what is already on file is
    the single most irritating thing a bot does, so code has the last word."""
    ready = profile(monthly_income=20_000_000)
    plan = planner.build("savings", facts.collect({"profile": ready}), ready, llm_wants_to_ask=True)
    assert plan.decision == planner.RESPOND


def test_planner_keeps_the_model_tool_order():
    p = profile(monthly_income=20_000_000, expenses={"Ăn": 4_000_000})
    plan = planner.build(
        "savings", facts.collect({"profile": p}), p, llm_tools=["savings", "budget"]
    )
    assert plan.tools == ["savings", "budget"]
    assert plan.source == "llm"


def test_planner_drops_a_debt_analysis_when_there_is_no_debt():
    """A debt breakdown of zero debts is a page of noughts that costs a model call."""
    p = profile(monthly_income=20_000_000, expenses={"Ăn": 4_000_000})
    plan = planner.build("full", facts.collect({"profile": p}), p)
    assert "debt" not in plan.tools
    assert plan.tools == ["budget", "savings"]


def test_planner_deduplicates_tools():
    p = profile(monthly_income=20_000_000)
    plan = planner.build(
        "savings", facts.collect({"profile": p}), p, llm_tools=["savings", "savings", "savings"]
    )
    assert plan.tools == ["savings"]


def test_allocation_follows_the_priority_waterfall():
    f = facts.collect(
        session(
            monthly_income=30_000_000,
            expenses={"Sinh hoạt": 12_000_000},
            savings_goal=100_000_000,
            goal_months=24,
        )
    )
    alloc = planner.build_allocation(f, rules.evaluate(f))
    assert alloc is not None
    assert alloc.living == 12_000_000
    assert alloc.emergency_fund > 0
    assert alloc.saving > 0
    assert alloc.total == pytest.approx(30_000_000)


def test_expensive_debt_takes_the_surplus_instead_of_investing():
    f = facts.collect(
        session(
            monthly_income=25_000_000,
            expenses={"Sinh hoạt": 10_000_000},
            debts=[
                {
                    "name": "Thẻ",
                    "amount": 30_000_000,
                    "interest_rate": 24.0,
                    "min_payment": 1_500_000,
                }
            ],
        )
    )
    alloc = planner.build_allocation(f, rules.evaluate(f))
    assert alloc is not None
    assert alloc.investing == 0, "đang có nợ lãi 24% mà vẫn đầu tư song song"
    assert alloc.debt_payment > 1_500_000, "phần dư chưa được dồn vào nợ"


def test_no_allocation_without_spending_data():
    """Splitting a known income against unknown expenses makes the whole surplus
    look free, and the plan allocates money the user has already spent."""
    f = facts.collect(session(monthly_income=15_000_000))
    assert planner.build_allocation(f, rules.evaluate(f)) is None


# ═══════════════════════════════════════════════════════════════════════════
# Layer 6 — Constraint checker
# ═══════════════════════════════════════════════════════════════════════════
def test_catches_the_impossible_plan_from_the_design_document():
    """Thu nhập 20tr, sinh hoạt 12tr, trả nợ 9tr, tiết kiệm 10tr → 31tr > 20tr."""
    f = facts.collect(session(**SPEC_CASE))
    implied = constraints.implied_allocation(f)
    assert implied is not None
    assert implied.total == 31_000_000
    assert "allocation_exceeds_income" in constraints.check(implied, f).codes


def test_repair_never_exceeds_income_and_keeps_the_floors():
    f = facts.collect(session(monthly_income=20_000_000, expenses={"Sinh hoạt": 12_000_000}))
    broken = planner.Allocation(
        living=12_000_000, debt_payment=0, emergency_fund=0, saving=15_000_000, investing=5_000_000
    )
    fixed = constraints.repair(broken, f)
    assert fixed.repaired
    assert fixed.allocation is not None
    assert fixed.allocation.total <= 20_000_000
    assert fixed.allocation.living == 12_000_000, "cắt vào tiền sinh hoạt"


def test_repair_caps_living_at_income_when_income_is_short():
    f = facts.collect(session(monthly_income=10_000_000, expenses={"Sinh hoạt": 14_000_000}))
    fixed = constraints.repair(planner.Allocation(living=14_000_000), f)
    assert fixed.allocation is not None
    assert fixed.allocation.total <= 10_000_000


def test_constraint_log_fields_carry_no_amounts():
    f = facts.collect(session(**SPEC_CASE))
    verdict = constraints.check(constraints.implied_allocation(f), f)
    assert "31000000" not in json.dumps(verdict.as_log_fields())


# ═══════════════════════════════════════════════════════════════════════════
# Layer 5 — Trade-offs
# ═══════════════════════════════════════════════════════════════════════════
def test_payoff_simulation_terminates_and_accrues_interest():
    debts = (facts.Debt("A", 10_000_000, 12.0, 500_000),)
    out = tradeoffs.simulate_payoff(debts, 1_000_000, "avalanche")
    assert out.finished
    assert 0 < out.months < tradeoffs.MAX_SIMULATION_MONTHS
    assert out.total_interest > 0


def test_payoff_simulation_reports_failure_instead_of_looping():
    """A budget below the interest never clears the debt. Say so; do not spin."""
    debts = (facts.Debt("A", 100_000_000, 24.0, 0.0),)
    out = tradeoffs.simulate_payoff(debts, 100_000, "avalanche")
    assert not out.finished


def test_avalanche_wins_when_the_rate_spread_is_real():
    f = facts.collect(
        session(
            monthly_income=40_000_000,
            expenses={"Sinh hoạt": 10_000_000},
            debts=[
                {
                    "name": "Thẻ",
                    "amount": 80_000_000,
                    "interest_rate": 24.0,
                    "min_payment": 2_000_000,
                },
                {
                    "name": "Vay",
                    "amount": 40_000_000,
                    "interest_rate": 6.0,
                    "min_payment": 1_000_000,
                },
            ],
        )
    )
    decisions = {t.code: t for t in tradeoffs.analyse(f, rules.evaluate(f))}
    assert decisions["debt_method"].chosen == "avalanche"


def test_goal_recovery_prefers_the_smallest_change():
    """A shortfall worth 7% of spending is a lifestyle tweak, not a new life."""
    f = facts.collect(
        session(
            monthly_income=25_000_000,
            expenses={"Sinh hoạt": 12_000_000},
            savings_goal=500_000_000,
            goal_months=36,
        )
    )
    decisions = {t.code: t for t in tradeoffs.analyse(f, rules.evaluate(f))}
    assert decisions["goal_recovery"].chosen in ("cut_expenses", "extend_timeline")


def test_every_tradeoff_commits_to_one_option():
    """Listing alternatives without choosing is a shrug with bullet points."""
    f = facts.collect(session(**SPEC_CASE))
    for decision in tradeoffs.analyse(f, rules.evaluate(f)):
        assert decision.chosen_option is not None
        assert decision.reason


# ═══════════════════════════════════════════════════════════════════════════
# Layer 4 + report — insights and the 7 sections
# ═══════════════════════════════════════════════════════════════════════════
def test_insights_are_conclusions_not_readouts():
    f = facts.collect(session(**SPEC_CASE))
    texts = [i.text for i in insights.derive(f, rules.evaluate(f))]
    assert texts, "không sinh được insight nào"
    assert any("ưu tiên" in t.lower() or "nên" in t.lower() for t in texts)


def test_report_has_the_seven_sections():
    result = engine.run(session(**SPEC_CASE), "full")
    rendered = result.report.render()
    for heading in (
        "Đánh giá hiện trạng",
        "Các vấn đề chính",
        "Kế hoạch theo giai đoạn",
        "Phân bổ dòng tiền",
        "Các giả định",
        "Rủi ro",
        "Khuyến nghị tiếp theo",
    ):
        assert heading in rendered, f"thiếu mục {heading}"


def test_report_always_states_its_assumptions():
    result = engine.run(session(**SPEC_CASE), "full")
    assert result.report.assumptions
    assert any("lạm phát" in a for a in result.report.assumptions)


def test_key_amounts_are_what_layer_8_must_preserve():
    result = engine.run(session(**SPEC_CASE), "full")
    amounts = result.report.key_amounts()
    assert amounts
    rendered = result.report.render()
    for amount in amounts:
        assert amount in rendered


# ═══════════════════════════════════════════════════════════════════════════
# Layer 7 — Review
# ═══════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize(
    "name,case",
    [
        ("thiếu dữ liệu", {}),
        ("chỉ có thu nhập", dict(monthly_income=15_000_000)),
        (
            "khoẻ mạnh",
            dict(
                monthly_income=30_000_000,
                expenses={"Sinh hoạt": 12_000_000},
                savings_goal=100_000_000,
                goal_months=24,
            ),
        ),
        ("chi vượt thu", dict(monthly_income=10_000_000, expenses={"Sinh hoạt": 14_000_000})),
        ("nợ nặng", SPEC_CASE),
    ],
)
def test_review_passes_on_every_realistic_profile(name, case):
    """The checklist must never deadlock: a profile it cannot approve is a turn
    the user never gets an answer to."""
    result = engine.run(session(**case), "full")
    assert result.review.passed, f"{name}: {result.review.failed} — {result.review.hint}"


def test_review_rejects_a_plan_that_does_not_add_up():
    f = facts.collect(session(monthly_income=20_000_000, expenses={"Sinh hoạt": 12_000_000}))
    findings = rules.evaluate(f)
    plan = planner.build(
        "full",
        f,
        dict(profile(monthly_income=20_000_000, expenses={"Sinh hoạt": 12_000_000})),
        findings=findings,
    )
    impossible = planner.Allocation(living=12_000_000, saving=50_000_000)
    verdict = constraints.check(impossible, f)
    verdict.allocation = impossible
    built = report.build(
        f, findings, insights.derive(f, findings), tradeoffs.analyse(f, findings), plan, verdict
    )
    outcome = review_layer.review(
        f,
        findings,
        insights.derive(f, findings),
        tradeoffs.analyse(f, findings),
        plan,
        verdict,
        built,
    )
    assert not outcome.passed
    assert "no_contradiction" in outcome.failed


def test_review_retry_is_bounded():
    result = engine.run(session(**SPEC_CASE), "full")
    assert result.attempts <= engine.MAX_REVIEW_ATTEMPTS


# ═══════════════════════════════════════════════════════════════════════════
# Engine — determinism and log safety
# ═══════════════════════════════════════════════════════════════════════════
def test_reasoning_is_deterministic():
    """Same input, same advice. Every run. That is the entire argument for doing
    this in code rather than asking a model."""
    first = engine.run(session(**SPEC_CASE), "full").report.render()
    second = engine.run(session(**SPEC_CASE), "full").report.render()
    assert first == second


def test_engine_log_fields_never_leak_money():
    result = engine.run(session(**SPEC_CASE), "full")
    dumped = json.dumps(result.as_log_fields(), ensure_ascii=False)
    for amount in ("20000000", "12000000", "300000000", "1000000000", "20.000.000", "12.000.000"):
        assert amount not in dumped, f"{amount} lọt vào trường log"


def test_no_goal_produces_no_plan_and_no_advice():
    result = engine.run(session(monthly_income=20_000_000), None)
    assert result.plan.tools == []
    assert result.plan.stages == []
