"""Layer 2 — Knowledge rules: the business logic of personal finance.

This layer produces FINDINGS, not sentences. A finding is a code plus the
numbers that triggered it. Turning it into something a person reads is Layer 4's
job, and phrasing it nicely is Layer 8's.

Keeping the two apart matters: the same finding has to be loggable (a code),
checkable by a test (a code), and speakable in any language (Layer 4 decides the
words). Bake the prose in here and all three get harder at once.

THE RULES, AND WHY THEY ARE CONSTANTS AND NOT MAGIC NUMBERS

Every threshold below is a documented, adjustable assumption — and each one is
surfaced to the user in the "Các giả định" section of the final report. A number
the user cannot see is a number they cannot disagree with.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .facts import Facts

# ── Tunable assumptions ───────────────────────────────────────────────────
# Emergency fund: the classic 3–6 months of living costs. More dependants means
# a longer runway, because more people are affected when income stops.
EMERGENCY_FUND_MONTHS_MIN = 3
EMERGENCY_FUND_MONTHS_MAX = 6

# Expected long-run return of a diversified portfolio, annual percent. Debt that
# costs more than this is a guaranteed loss; paying it beats investing.
EXPECTED_INVESTMENT_RETURN = 7.0

# Above this share of income going to minimum debt payments, the household has no
# room to absorb a shock.
DEBT_SERVICE_RATIO_LIMIT = 0.40

# Total debt measured in years of income. Past this, the balance itself is the
# problem, regardless of how comfortable the monthly payment looks.
DEBT_TO_ANNUAL_INCOME_LIMIT = 1.0

# A goal is only worth calling infeasible when it misses by a real margin;
# missing by 2% is a rounding argument, not a plan failure.
GOAL_TOLERANCE = 1.02

CRITICAL = "critical"
WARNING = "warning"
INFO = "info"

_SEVERITY_ORDER = {CRITICAL: 0, WARNING: 1, INFO: 2}


@dataclass(frozen=True)
class Finding:
    """One business-rule conclusion.

    Attributes:
        code: Stable identifier, e.g. ``"debt_service_ratio_high"``. This is what
            logs and tests key on.
        severity: ``critical`` blocks a plan, ``warning`` shapes it, ``info``
            merely informs.
        data: The numbers behind the finding. Read by Layer 4 to build the
            sentence and by Layer 6 to repair the plan — never logged.
    """

    code: str
    severity: str
    data: dict[str, Any] = field(default_factory=dict)


def emergency_fund_months(facts: Facts) -> int:
    """How many months of living costs this household should hold in cash.

    Base is 3 months, plus one per dependant, capped at 6. A single person with a
    stable job does not need the same runway as a family of four.
    """
    months = EMERGENCY_FUND_MONTHS_MIN + max(0, facts.dependants)
    return min(months, EMERGENCY_FUND_MONTHS_MAX)


def emergency_fund_target(facts: Facts) -> float:
    """The cash cushion this household should build, in dong."""
    return facts.monthly_expense * emergency_fund_months(facts)


def evaluate(facts: Facts) -> list[Finding]:
    """Run every rule against the facts.

    Args:
        facts: The Layer 1 view.

    Returns:
        Findings ordered by severity, most serious first. An empty list means
        nothing in the rulebook has anything to say — which for a profile with
        almost no data is the honest answer.
    """
    found: list[Finding] = []

    # ── Cash flow: does the money even balance? ───────────────────────────
    # Checked before anything else. Every later rule assumes there is something
    # left over to allocate, and if there is not, that is the whole story.
    if facts.has_income and facts.has_expenses and facts.disposable_income <= 0:
        found.append(
            Finding(
                "cash_flow_negative",
                CRITICAL,
                {
                    "income": facts.monthly_income,
                    "expense": facts.monthly_expense,
                    "gap": facts.monthly_expense - facts.monthly_income,
                },
            )
        )

    # ── Obligations against income ────────────────────────────────────────
    # Living costs plus minimum debt payments are both floors: neither can be cut
    # by rearranging a budget. When they alone exceed income, no allocation can
    # balance, and saying so is the advice — not a planning failure to retry.
    if facts.has_income and (
        facts.monthly_expense + facts.total_min_payment > facts.monthly_income + 1.0
    ):
        found.append(
            Finding(
                "obligations_exceed_income",
                CRITICAL,
                {
                    "income": facts.monthly_income,
                    "expense": facts.monthly_expense,
                    "min_payment": facts.total_min_payment,
                    "gap": facts.monthly_expense + facts.total_min_payment - facts.monthly_income,
                },
            )
        )

    # ── Debt service ratio ────────────────────────────────────────────────
    if facts.has_debts and facts.has_income:
        ratio = facts.debt_service_ratio
        if ratio > DEBT_SERVICE_RATIO_LIMIT:
            found.append(
                Finding(
                    "debt_service_ratio_high",
                    CRITICAL,
                    {
                        "ratio": ratio,
                        "limit": DEBT_SERVICE_RATIO_LIMIT,
                        "payment": facts.total_min_payment,
                        "income": facts.monthly_income,
                    },
                )
            )

    # ── Debt size relative to income ──────────────────────────────────────
    # The payment can look manageable while the balance still takes a decade to
    # clear. Both readings matter, so both are rules.
    if facts.has_debts and facts.has_income:
        annual_income = facts.monthly_income * 12
        years = facts.total_debt / annual_income if annual_income else 0.0
        if years > DEBT_TO_ANNUAL_INCOME_LIMIT:
            found.append(
                Finding(
                    "debt_to_income_high",
                    WARNING,
                    {
                        "years_of_income": years,
                        "total_debt": facts.total_debt,
                        "annual_income": annual_income,
                        "limit": DEBT_TO_ANNUAL_INCOME_LIMIT,
                    },
                )
            )

    # ── Debt versus investing ─────────────────────────────────────────────
    # Paying off an 8%/year debt is a risk-free 8%/year return. No portfolio
    # offers that with certainty, so the comparison is not close.
    if facts.has_debts and facts.highest_interest_rate > EXPECTED_INVESTMENT_RETURN:
        found.append(
            Finding(
                "debt_before_investing",
                WARNING,
                {
                    "rate": facts.highest_interest_rate,
                    "expected_return": EXPECTED_INVESTMENT_RETURN,
                    "total_debt": facts.total_debt,
                },
            )
        )

    # ── Emergency fund ────────────────────────────────────────────────────
    if facts.has_expenses:
        found.append(
            Finding(
                "emergency_fund_target",
                INFO,
                {
                    "months": emergency_fund_months(facts),
                    "amount": emergency_fund_target(facts),
                    "monthly_expense": facts.monthly_expense,
                },
            )
        )

    # ── Savings goal feasibility ──────────────────────────────────────────
    required = facts.required_monthly_saving
    if required > 0 and facts.has_income:
        available = facts.free_cash_flow
        if required > max(available, 0.0) * GOAL_TOLERANCE:
            found.append(
                Finding(
                    "savings_goal_infeasible",
                    CRITICAL,
                    {
                        "required": required,
                        "available": available,
                        "goal": facts.savings_goal,
                        "months": facts.goal_months,
                        "feasible_months": _months_to_reach(facts.savings_goal, available),
                    },
                )
            )
        else:
            found.append(
                Finding(
                    "savings_goal_feasible",
                    INFO,
                    {
                        "required": required,
                        "available": available,
                        "goal": facts.savings_goal,
                        "months": facts.goal_months,
                    },
                )
            )
    elif facts.has_goal and facts.goal_months <= 0 and facts.has_income:
        # A goal with no deadline: still worth reporting how long it would take at
        # the current rate, which is more useful than asking for a deadline.
        found.append(
            Finding(
                "savings_goal_undated",
                INFO,
                {
                    "goal": facts.savings_goal,
                    "available": facts.free_cash_flow,
                    "feasible_months": _months_to_reach(facts.savings_goal, facts.free_cash_flow),
                },
            )
        )

    found.sort(key=lambda f: _SEVERITY_ORDER.get(f.severity, 9))
    return found


def _months_to_reach(goal: float, monthly: float) -> int:
    """Months needed to save ``goal`` at ``monthly`` per month, rounded up.

    Returns 0 when the goal is unreachable at that rate — the caller reads 0 as
    "never at this pace", which is exactly what a non-positive surplus means.
    """
    if goal <= 0 or monthly <= 0:
        return 0
    return int(-(-goal // monthly))


def by_code(findings: list[Finding]) -> dict[str, Finding]:
    """Index findings by code, for the layers that look one up by name."""
    return {f.code: f for f in findings}


def has(findings: list[Finding], code: str) -> bool:
    return any(f.code == code for f in findings)


def codes(findings: list[Finding]) -> list[str]:
    """Just the codes — this is the log-safe projection of a finding list."""
    return [f.code for f in findings]
