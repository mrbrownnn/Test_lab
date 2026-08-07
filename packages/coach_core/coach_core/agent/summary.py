"""Turn analyst output into an answer for the user — DO NOT EDIT.

THE PROBLEM THIS FILE EXISTS TO SOLVE

The ``reply`` returned to the user only ever came from the ROUTER, and the router
runs BEFORE the analysts. The consequence: the service pays for a model call to
produce a financial plan, that plan then sits quietly in the right-hand panel,
and the chat box shows a sentence the router made up before it knew anything::

    user:        "lên kế hoạch giùm tôi"
    savings:ok   → a complete, validated SavingsStrategy
    chat shows:  "Bạn có thể cho tôi biết chi tiêu hàng tháng không?"

The user asked for a plan, the service produced a plan, and the user cannot read
it.

THE FIX: BUILD THE ANSWER FROM ALREADY-VALIDATED DATA

No extra model call. The data has been through pydantic already, so it only needs
reading out into sentences. Cheaper (0 tokens), faster (0 ms), and it never
invents a number — those are the three reasons to do this part in code rather
than with yet another model call.
"""

from __future__ import annotations

from typing import Any

from .money import format_vnd


def _min_debt_payment(profile: dict) -> float:
    """Monthly floor for debt: the stated minimum, or the interest if none is stated.

    Mirrors ``reasoning.facts.Facts.total_min_payment`` deliberately. Two places
    computing "spare money" two different ways is how one paragraph ends up saying
    39 months while the next says 67.
    """
    total = 0.0
    for debt in profile.get("debts") or []:
        if not isinstance(debt, dict):
            continue
        try:
            minimum = debt.get("min_payment")
            if minimum is not None:
                total += float(minimum)
            else:
                total += (
                    float(debt.get("amount") or 0)
                    * (float(debt.get("interest_rate") or 0) / 100.0)
                    / 12.0
                )
        except (TypeError, ValueError):
            continue
    return total


def _months_to_goal(profile: dict) -> int | None:
    """How many months until the savings goal is reached, computed from the profile.

    Args:
        profile: The financial profile.

    Returns:
        The number of months rounded up, or None if data is missing or there is
        no surplus at all.

    Note:
        Debt minimums come out before anything is called spare. Money already owed
        to a lender cannot also be saved, and treating it as available is how a
        plan promises a timeline the user cannot hit.

        This is a division, not a judgement call — so let code do it. The model
        can do the arithmetic too, but it produces a different number on
        different turns.
    """
    goal = float(profile.get("savings_goal") or 0)
    income = float(profile.get("monthly_income") or 0)
    expenses = sum(float(v or 0) for v in (profile.get("expenses") or {}).values())
    surplus = income - expenses - _min_debt_payment(profile)
    if goal <= 0 or surplus <= 0:
        return None
    return int(-(-goal // surplus))  # round UP


def _bullet(label: str, value: str) -> str:
    return f"• {label}: {value}"


def summarize_savings(data: dict[str, Any], profile: dict) -> str:
    """Build the answer for a savings plan."""
    parts = []
    fund = data.get("emergency_fund") or {}
    if fund.get("recommended_amount"):
        parts.append(_bullet("Quỹ khẩn cấp nên có", format_vnd(float(fund["recommended_amount"]))))
    if fund.get("current_status"):
        parts.append(_bullet("Tình trạng hiện tại", str(fund["current_status"])))

    months = _months_to_goal(profile)
    if months:
        goal = format_vnd(float(profile["savings_goal"]))
        # Same subtraction as _months_to_goal, debt minimums included — the rate
        # and the timeline printed on one line have to come from one number.
        surplus = (
            float(profile.get("monthly_income") or 0)
            - sum(float(v or 0) for v in (profile.get("expenses") or {}).values())
            - _min_debt_payment(profile)
        )
        parts.append(
            _bullet(f"Để đạt {goal}", f"dành {format_vnd(surplus)}/tháng → khoảng {months} tháng")
        )

    for r in (data.get("recommendations") or [])[:4]:
        category = str(r.get("category", "")).strip()
        amount = r.get("amount")
        rationale = str(r.get("rationale") or "").strip()
        detail = format_vnd(float(amount)) if amount else ""
        if rationale:
            detail = f"{detail} — {rationale}" if detail else rationale
        if category:
            parts.append(_bullet(category, detail or "—"))

    return "\n".join(parts)


def summarize_budget(data: dict[str, Any], profile: dict) -> str:
    """Build the answer for a spending analysis."""
    parts = []
    if data.get("total_expenses"):
        parts.append(_bullet("Tổng chi mỗi tháng", format_vnd(float(data["total_expenses"]))))

    categories = data.get("spending_categories") or []
    if categories:
        top = sorted(categories, key=lambda x: float(x.get("amount") or 0), reverse=True)[:3]
        detail = ", ".join(
            f"{c.get('category')} {format_vnd(float(c.get('amount') or 0))}" for c in top
        )
        parts.append(_bullet("Chiếm nhiều nhất", detail))

    for r in (data.get("recommendations") or [])[:4]:
        advice = str(r.get("recommendation") or "").strip()
        potential = r.get("potential_savings")
        if advice:
            suffix = f" (tiết kiệm ~{format_vnd(float(potential))}/tháng)" if potential else ""
            parts.append(f"• {advice}{suffix}")

    return "\n".join(parts)


def summarize_debt(data: dict[str, Any], profile: dict) -> str:
    """Build the answer for a debt payoff plan."""
    parts = []
    if data.get("total_debt"):
        parts.append(_bullet("Tổng nợ", format_vnd(float(data["total_debt"]))))

    plans = data.get("payoff_plans") or {}
    for key, label in (("avalanche", "Trả lãi cao trước"), ("snowball", "Trả khoản nhỏ trước")):
        plan = plans.get(key) or {}
        if plan.get("months_to_payoff"):
            interest = plan.get("total_interest")
            suffix = f", tổng lãi {format_vnd(float(interest))}" if interest else ""
            parts.append(_bullet(label, f"{plan['months_to_payoff']} tháng{suffix}"))

    for r in (data.get("recommendations") or [])[:3]:
        title = str(r.get("title") or "").strip()
        if title:
            parts.append(f"• {title}")

    return "\n".join(parts)


_SUMMARIZERS = {
    "savings": summarize_savings,
    "budget": summarize_budget,
    "debt": summarize_debt,
}


def summarize(kind: str, data: dict | None, profile: dict) -> str:
    """Build the answer for any analyst.

    Args:
        kind: ``"budget"``, ``"savings"`` or ``"debt"``.
        data: The validated result, or None if the analyst failed.
        profile: The financial profile, used to compute a few extra numbers.

    Returns:
        A multi-line string, or empty if there is nothing to say. The caller
        decides whether to append it to ``reply``.
    """
    if not data or kind not in _SUMMARIZERS:
        return ""
    try:
        return _SUMMARIZERS[kind](data, profile)
    except (TypeError, ValueError, KeyError):
        # The data went through pydantic so this is rare, but an answer missing a
        # few lines still beats a 500.
        return ""
