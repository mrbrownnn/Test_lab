"""Layer 1 — Facts: gather everything that is known.

This layer does NOT reason. It reads the session (profile, prior tool results,
dialogue state) and exposes one normalised, immutable view of it.

The derived properties here are arithmetic, not judgement: a total is a sum, a
ratio is a division. The moment a number needs interpreting ("is that ratio too
high?") it belongs in ``rules.py``, not here.

Why a frozen dataclass rather than passing the raw profile dict around: every
later layer reads the same field names, and none of them can accidentally mutate
the user's data while "just having a look".
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

ANALYSIS_KEYS = ("budget", "savings", "debt")


@dataclass(frozen=True)
class Debt:
    """One debt, normalised.

    Attributes:
        name: Free-form label the user gave it.
        amount: Outstanding balance, in dong.
        interest_rate: Annual rate in percent (8.0 means 8%/year).
        min_payment: Minimum monthly payment in dong, or None if unknown.
    """

    name: str
    amount: float
    interest_rate: float
    min_payment: float | None = None

    @property
    def monthly_interest(self) -> float:
        """Interest accruing this month at the current balance."""
        return self.amount * (self.interest_rate / 100.0) / 12.0


@dataclass(frozen=True)
class Facts:
    """Everything known about the user, in one place.

    Attributes:
        monthly_income: Take-home income per month, in dong.
        dependants: How many people depend on this income.
        expenses: Category → monthly amount, in dong.
        debts: Every outstanding debt.
        savings_goal: Target amount the user wants to save, in dong.
        goal_months: Deadline for that goal, in months.
        analyses: Validated results from earlier tool runs, keyed by tool name.
    """

    monthly_income: float = 0.0
    dependants: int = 0
    expenses: Mapping[str, float] = field(default_factory=dict)
    debts: tuple[Debt, ...] = ()
    savings_goal: float = 0.0
    goal_months: int = 0
    analyses: Mapping[str, dict] = field(default_factory=dict)

    # ── aggregation only, no interpretation ──────────────────────────────
    @property
    def monthly_expense(self) -> float:
        return sum(float(v or 0) for v in self.expenses.values())

    @property
    def disposable_income(self) -> float:
        """What is left after living costs, before debt and saving."""
        return self.monthly_income - self.monthly_expense

    @property
    def total_debt(self) -> float:
        return sum(d.amount for d in self.debts)

    @property
    def total_min_payment(self) -> float:
        """Sum of minimum payments. A debt with no stated minimum contributes its
        monthly interest, because that is the floor below which the balance grows."""
        return sum(
            d.min_payment if d.min_payment is not None else d.monthly_interest for d in self.debts
        )

    @property
    def highest_interest_rate(self) -> float:
        return max((d.interest_rate for d in self.debts), default=0.0)

    @property
    def debt_service_ratio(self) -> float:
        """Minimum debt payments as a share of income. 0.0 when there is no income."""
        if self.monthly_income <= 0:
            return 0.0
        return self.total_min_payment / self.monthly_income

    @property
    def required_monthly_saving(self) -> float:
        """How much must go aside each month to hit the goal on time.

        Returns 0.0 when there is no goal or no deadline — an undated goal has no
        required rate, and dividing by zero is not an opinion worth having.
        """
        if self.savings_goal <= 0 or self.goal_months <= 0:
            return 0.0
        return self.savings_goal / self.goal_months

    @property
    def free_cash_flow(self) -> float:
        """Income minus living costs minus minimum debt payments."""
        return self.disposable_income - self.total_min_payment

    # ── presence flags, used by the planner to know what is missing ──────
    @property
    def has_income(self) -> bool:
        return self.monthly_income > 0

    @property
    def has_expenses(self) -> bool:
        return self.monthly_expense > 0

    @property
    def has_debts(self) -> bool:
        return bool(self.debts)

    @property
    def has_goal(self) -> bool:
        return self.savings_goal > 0

    def as_log_fields(self) -> dict:
        """Shape only — never values. Financial data does not belong in logs.

        Mirrors ``observability.redact.shape_of``: counts and booleans describe
        whether the reasoning had enough to work with, without telling anyone what
        the user earns.
        """
        return {
            "has_income": self.has_income,
            "expense_categories": len(self.expenses),
            "debt_count": len(self.debts),
            "has_goal": self.has_goal,
            "prior_analyses": sorted(self.analyses),
        }


def _as_debt(raw: Any) -> Debt | None:
    """Coerce one stored debt dict into a Debt, or None if it is unusable."""
    if not isinstance(raw, dict):
        return None
    try:
        amount = float(raw.get("amount") or 0)
    except (TypeError, ValueError):
        return None
    try:
        rate = float(raw.get("interest_rate") or 0)
    except (TypeError, ValueError):
        rate = 0.0
    minimum = raw.get("min_payment")
    try:
        minimum = float(minimum) if minimum is not None else None
    except (TypeError, ValueError):
        minimum = None
    return Debt(
        name=str(raw.get("name") or "Khoản nợ"),
        amount=amount,
        interest_rate=rate,
        min_payment=minimum,
    )


def collect(session: Mapping[str, Any]) -> Facts:
    """Read one session into a Facts view.

    Args:
        session: The session dict from ``agent/profile.py``.

    Returns:
        A Facts instance. Missing or malformed pieces become zeros and empties
        rather than raising — a partially filled profile is the normal state of a
        conversation in progress, not an error.
    """
    profile = session.get("profile") or {}

    expenses: dict[str, float] = {}
    for key, value in (profile.get("expenses") or {}).items():
        try:
            expenses[str(key)] = float(value or 0)
        except (TypeError, ValueError):
            continue

    debts = tuple(d for d in (_as_debt(x) for x in (profile.get("debts") or [])) if d)

    def as_float(key: str) -> float:
        try:
            return float(profile.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0

    def as_int(key: str) -> int:
        try:
            return int(profile.get(key) or 0)
        except (TypeError, ValueError):
            return 0

    analyses = {k: session[k] for k in ANALYSIS_KEYS if isinstance(session.get(k), dict)}

    return Facts(
        monthly_income=as_float("monthly_income"),
        dependants=as_int("dependants"),
        expenses=expenses,
        debts=debts,
        savings_goal=as_float("savings_goal"),
        goal_months=as_int("goal_months"),
        analyses=analyses,
    )
