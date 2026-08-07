"""Layer 6 — Constraint checker: is this plan arithmetically possible?

The failure this layer exists to prevent::

    Thu nhập      20.000.000đ
    Sinh hoạt     12.000.000đ
    Trả nợ         9.000.000đ
    Tiết kiệm     10.000.000đ
    ─────────────────────────
    Tổng          31.000.000đ   >   20.000.000đ

Every line of that plan is individually sensible. Together they are impossible.
Nobody notices, because each number was produced by a different step and no step
was responsible for the sum.

That is the whole job here: add it up, and refuse to send a plan that does not
balance. A model asked to check this will usually say it looks fine.

A repaired plan is still a plan. An impossible one is a lie with a nice layout.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .facts import Facts
from .planner import Allocation

# Rounding slack, in dong. Cent-level drift from repeated rounding is not a
# constraint violation and should not be reported as one.
EPSILON = 1.0


@dataclass(frozen=True)
class Violation:
    """One broken constraint.

    Attributes:
        code: Stable identifier, safe to log.
        data: The numbers involved — used to repair, never logged.
    """

    code: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class ConstraintReport:
    """The verdict on one allocation.

    Attributes:
        ok: True when nothing is broken.
        violations: What is broken, if anything.
        repaired: True when the allocation handed back is not the one passed in.
        allocation: The allocation that was checked — repaired if ``repaired``.
    """

    ok: bool = True
    violations: list[Violation] = field(default_factory=list)
    repaired: bool = False
    allocation: Allocation | None = None

    @property
    def codes(self) -> list[str]:
        return [v.code for v in self.violations]

    def as_log_fields(self) -> dict:
        """Codes only — the data carries the user's income."""
        return {
            "constraints_ok": self.ok,
            "constraint_violations": self.codes,
            "constraints_repaired": self.repaired,
        }


def implied_allocation(facts: Facts) -> Allocation | None:
    """The plan the user's own statements imply, before anyone checks it.

    Living costs as stated, minimum debt payments as owed, and the saving rate the
    stated goal demands. This is the allocation from the docstring above — the one
    that adds up to more than the income — and running it through ``check`` is how
    an impossible goal gets caught as arithmetic rather than as a feeling.
    """
    if not facts.has_income:
        return None
    return Allocation(
        living=facts.monthly_expense,
        debt_payment=facts.total_min_payment,
        emergency_fund=0.0,
        saving=facts.required_monthly_saving,
        investing=0.0,
    )


def check(allocation: Allocation | None, facts: Facts) -> ConstraintReport:
    """Verify an allocation against the facts. Does not modify anything.

    Args:
        allocation: The split to verify, or None.
        facts: The Layer 1 view.

    Returns:
        A ConstraintReport. A None allocation is reported as ok with no
        violations — there is nothing to contradict.
    """
    if allocation is None:
        return ConstraintReport(ok=True, allocation=None)

    violations: list[Violation] = []

    for name, value in (
        ("living", allocation.living),
        ("debt_payment", allocation.debt_payment),
        ("emergency_fund", allocation.emergency_fund),
        ("saving", allocation.saving),
        ("investing", allocation.investing),
    ):
        if value < -EPSILON:
            violations.append(Violation("negative_line", {"line": name, "value": value}))

    total = allocation.total
    if total > facts.monthly_income + EPSILON:
        violations.append(
            Violation(
                "allocation_exceeds_income",
                {
                    "total": total,
                    "income": facts.monthly_income,
                    "over": total - facts.monthly_income,
                },
            )
        )

    if allocation.living + EPSILON < facts.monthly_expense:
        violations.append(
            Violation(
                "living_not_covered",
                {
                    "allocated": allocation.living,
                    "needed": facts.monthly_expense,
                },
            )
        )

    if facts.has_debts and allocation.debt_payment + EPSILON < facts.total_min_payment:
        violations.append(
            Violation(
                "minimum_payment_not_covered",
                {
                    "allocated": allocation.debt_payment,
                    "needed": facts.total_min_payment,
                },
            )
        )

    # Investing while there is no cushion is the sequence that turns one bad month
    # into a sold-at-a-loss position plus new debt.
    if allocation.investing > EPSILON and allocation.emergency_fund <= EPSILON:
        violations.append(
            Violation(
                "investing_before_emergency_fund",
                {
                    "investing": allocation.investing,
                },
            )
        )

    return ConstraintReport(
        ok=not violations, violations=violations, repaired=False, allocation=allocation
    )


def repair(allocation: Allocation | None, facts: Facts) -> ConstraintReport:
    """Check an allocation and, if it is impossible, cut it back until it is not.

    Money is removed in reverse priority order — investing first, then goal
    saving, then the emergency contribution, then anything above the debt
    minimums. Living costs and minimum payments are floors and are never cut:
    a plan that "balances" by not eating is not a plan.

    Returns:
        A ConstraintReport whose ``allocation`` is safe to show. ``violations``
        still lists what was originally wrong, because the user is entitled to
        know their stated goal did not fit.
    """
    report = check(allocation, facts)
    if report.ok or allocation is None:
        return report

    living = max(allocation.living, facts.monthly_expense)
    min_debt = facts.total_min_payment if facts.has_debts else 0.0
    debt_payment = max(allocation.debt_payment, min_debt)

    budget = facts.monthly_income
    # Floors first. If they alone exceed income, the shortfall is real and no
    # rearranging fixes it — that is `cash_flow_negative` or
    # `obligations_exceed_income`, both reported by Layer 2.
    remaining = budget - living - debt_payment
    if remaining < 0:
        # Show what the income can actually cover, not what the bills demand.
        # An allocation totalling more than the income would be a fourth number
        # contradicting the three above it.
        capped_living = min(living, budget)
        fixed = Allocation(
            living=round(capped_living, 2), debt_payment=round(max(budget - capped_living, 0.0), 2)
        )
        return ConstraintReport(
            ok=False, violations=report.violations, repaired=True, allocation=fixed
        )

    emergency = min(allocation.emergency_fund, remaining)
    remaining -= emergency
    saving = min(allocation.saving, remaining)
    remaining -= saving
    investing = min(allocation.investing, remaining)

    # Never invest on top of an empty cushion; move it to the cushion instead.
    # Only when there is a cushion to build: with no spending figure the target is
    # zero, and shovelling the whole surplus into a fund of unknown size would be
    # inventing advice out of missing data.
    from . import rules  # local import: rules imports facts, not constraints

    if investing > EPSILON and emergency <= EPSILON and rules.emergency_fund_target(facts) > 0:
        emergency, investing = investing, 0.0

    fixed = Allocation(
        living=round(living, 2),
        debt_payment=round(debt_payment, 2),
        emergency_fund=round(emergency, 2),
        saving=round(saving, 2),
        investing=round(investing, 2),
    )
    return ConstraintReport(ok=False, violations=report.violations, repaired=True, allocation=fixed)
