"""Layer 5 — Trade-off analysis: compare the options, then actually choose one.

Listing options is not advice. "You could pay debt down, or you could invest" is
the financial equivalent of shrugging. This layer scores the alternatives against
the user's own numbers and commits to one, with the reason attached.

Every comparison here is computed, not asserted. The avalanche-versus-snowball
answer comes from simulating both payoff schedules month by month, so the
recommendation carries a real interest figure rather than the usual "generally
speaking, avalanche saves more".
"""

from __future__ import annotations

from dataclasses import dataclass

from coach_core.agent.money import format_vnd

from . import rules
from .facts import Debt, Facts

# A payoff simulation that has not finished in 50 years is not a plan, it is a
# non-terminating loop with a nice name.
MAX_SIMULATION_MONTHS = 600

# Below this gap in annual rates, avalanche and snowball land in the same place,
# so the tie-break goes to the one people actually stick with.
MEANINGFUL_RATE_SPREAD = 2.0

# An expense cut deeper than this is not a lifestyle adjustment, it is a
# different life. Past it, recommend earning more instead.
MAX_REASONABLE_EXPENSE_CUT = 0.20


@dataclass(frozen=True)
class Option:
    """One alternative under consideration.

    Attributes:
        code: Stable identifier, safe to log.
        title: What the user reads.
        pros: Reasons in favour, already phrased.
        cons: Costs of choosing it.
        score: Higher is better. Only compared within one trade-off.
    """

    code: str
    title: str
    pros: tuple[str, ...] = ()
    cons: tuple[str, ...] = ()
    score: float = 0.0


@dataclass(frozen=True)
class TradeOff:
    """One decision, its alternatives, and the choice made.

    Attributes:
        code: Stable identifier for the decision itself.
        question: The decision, phrased for the user.
        options: The alternatives, best first.
        chosen: ``code`` of the selected option.
        reason: Why that one, in the user's own numbers.
    """

    code: str
    question: str
    options: tuple[Option, ...]
    chosen: str
    reason: str

    @property
    def chosen_option(self) -> Option | None:
        return next((o for o in self.options if o.code == self.chosen), None)


@dataclass
class PayoffOutcome:
    """The result of simulating one payoff strategy."""

    months: int = 0
    total_interest: float = 0.0
    finished: bool = False


def simulate_payoff(debts: tuple[Debt, ...], monthly_budget: float, strategy: str) -> PayoffOutcome:
    """Simulate paying off every debt, month by month.

    Args:
        debts: The debts to clear.
        monthly_budget: Total available for debt each month, in dong.
        strategy: ``"avalanche"`` (highest rate first) or ``"snowball"``
            (smallest balance first).

    Returns:
        A PayoffOutcome. ``finished`` is False when the budget cannot outrun the
        interest — in that case ``months`` and ``total_interest`` describe the
        capped simulation and must not be presented as a plan.

    Note:
        Interest accrues first, then the payment lands. Doing it the other way
        round quietly understates the cost of every debt by one month of interest.
    """
    if not debts or monthly_budget <= 0:
        return PayoffOutcome()

    balances = [
        [
            d.name,
            float(d.amount),
            float(d.interest_rate),
            float(d.min_payment) if d.min_payment is not None else 0.0,
        ]
        for d in debts
        if d.amount > 0
    ]
    if not balances:
        return PayoffOutcome(finished=True)

    total_interest = 0.0
    months = 0
    while any(b[1] > 0.005 for b in balances) and months < MAX_SIMULATION_MONTHS:
        months += 1
        for b in balances:
            if b[1] > 0:
                interest = b[1] * (b[2] / 100.0) / 12.0
                b[1] += interest
                total_interest += interest

        budget = monthly_budget
        # Minimums first — skipping one is a fee and a credit-score hit, which no
        # payoff strategy is worth.
        for b in balances:
            if b[1] <= 0 or budget <= 0:
                continue
            pay = min(b[3], b[1], budget)
            b[1] -= pay
            budget -= pay

        # Everything left over goes at one target, chosen by strategy.
        active = [b for b in balances if b[1] > 0]
        if active and budget > 0:
            if strategy == "snowball":
                target = min(active, key=lambda b: b[1])
            else:
                target = max(active, key=lambda b: b[2])
            pay = min(budget, target[1])
            target[1] -= pay
            budget -= pay

        if budget >= monthly_budget:
            # Nothing could be paid at all: the budget is below the minimums and
            # the balances only grow from here.
            break

    finished = all(b[1] <= 0.005 for b in balances)
    return PayoffOutcome(months=months, total_interest=round(total_interest, 2), finished=finished)


def _debt_versus_investing(facts: Facts, findings: list[rules.Finding]) -> TradeOff | None:
    if not facts.has_debts or facts.free_cash_flow <= 0:
        return None

    rate = facts.highest_interest_rate
    expected = rules.EXPECTED_INVESTMENT_RETURN
    pay_first = Option(
        "pay_debt_first",
        "Ưu tiên trả nợ",
        pros=(
            f"Giảm lãi phải trả, tương đương lợi suất chắc chắn {rate:.1f}%/năm",
            "Giảm rủi ro: hết nợ là hết áp lực trả hàng tháng",
        ),
        cons=("Tài sản đầu tư tăng chậm hơn trong giai đoạn đầu",),
        score=rate,
    )
    invest_too = Option(
        "invest_in_parallel",
        "Đầu tư song song",
        pros=(
            f"Tài sản bắt đầu tăng sớm, kỳ vọng {expected:.1f}%/năm",
            "Tận dụng được thời gian, yếu tố quan trọng nhất của lãi kép",
        ),
        cons=(
            "Chịu biến động thị trường trong khi vẫn còn áp lực nợ",
            "Lợi suất đầu tư là kỳ vọng, còn lãi vay là chắc chắn",
        ),
        score=expected,
    )
    if rate > expected:
        chosen, reason = (
            "pay_debt_first",
            (
                f"Nợ đang chịu lãi {rate:.1f}%/năm, cao hơn mức sinh lời kỳ vọng "
                f"{expected:.1f}%/năm. Trả bớt nợ cho lợi ích chắc chắn hơn đầu tư."
            ),
        )
        options = (pay_first, invest_too)
    else:
        chosen, reason = (
            "invest_in_parallel",
            (
                f"Lãi vay {rate:.1f}%/năm thấp hơn mức sinh lời kỳ vọng {expected:.1f}%/năm, "
                "nên vừa trả nợ theo kỳ hạn vừa đầu tư là hợp lý."
            ),
        )
        options = (invest_too, pay_first)

    return TradeOff(
        "debt_vs_investing",
        "Nên dồn tiền trả nợ trước, hay vừa trả nợ vừa đầu tư?",
        options,
        chosen,
        reason,
    )


def _avalanche_versus_snowball(facts: Facts) -> TradeOff | None:
    if len(facts.debts) < 2:
        return None

    budget = max(facts.total_min_payment, facts.free_cash_flow + facts.total_min_payment)
    avalanche = simulate_payoff(facts.debts, budget, "avalanche")
    snowball = simulate_payoff(facts.debts, budget, "snowball")
    if not (avalanche.finished and snowball.finished):
        return None

    saved = snowball.total_interest - avalanche.total_interest
    spread = facts.highest_interest_rate - min(d.interest_rate for d in facts.debts)

    avalanche_opt = Option(
        "avalanche",
        "Trả khoản lãi cao trước (avalanche)",
        pros=(
            f"Tổng lãi phải trả {format_vnd(avalanche.total_interest)}, "
            f"xong sau {avalanche.months} tháng",
            "Tối ưu về mặt số học",
        ),
        cons=("Khoản nợ đầu tiên có thể lâu mới dứt điểm, dễ nản",),
        score=-avalanche.total_interest,
    )
    snowball_opt = Option(
        "snowball",
        "Trả khoản nhỏ trước (snowball)",
        pros=("Dứt điểm khoản đầu tiên sớm hơn, tạo động lực duy trì kế hoạch",),
        cons=(
            f"Tổng lãi {format_vnd(snowball.total_interest)}, "
            f"nhiều hơn avalanche {format_vnd(max(saved, 0))}",
        ),
        score=-snowball.total_interest,
    )

    if abs(saved) < 1.0:
        # Both strategies attack the same debt first — which happens whenever the
        # highest-rate balance is also the smallest. Saying "the rates are too
        # close to matter" here would be false: they can differ hugely and still
        # produce identical schedules.
        chosen = "avalanche"
        reason = (
            "Khoản lãi cao nhất cũng chính là khoản dư nợ nhỏ nhất, nên hai "
            "cách cho ra cùng một lịch trả và cùng một số tiền lãi."
        )
        options = (avalanche_opt, snowball_opt)
    elif spread >= MEANINGFUL_RATE_SPREAD and saved > 0:
        chosen = "avalanche"
        reason = (
            f"Chênh lệch lãi suất giữa các khoản là {spread:.1f} điểm phần trăm, "
            f"đủ lớn để avalanche tiết kiệm {format_vnd(saved)} tiền lãi."
        )
        options = (avalanche_opt, snowball_opt)
    else:
        chosen = "snowball"
        reason = (
            f"Chênh lệch lãi suất chỉ {spread:.1f} điểm phần trăm nên hai cách "
            f"gần như tương đương (chênh {format_vnd(abs(saved))}); chọn cách dễ "
            "duy trì hơn."
        )
        options = (snowball_opt, avalanche_opt)

    return TradeOff("debt_method", "Trả khoản nợ nào trước?", options, chosen, reason)


def _goal_recovery(facts: Facts, findings: list[rules.Finding]) -> TradeOff | None:
    finding = rules.by_code(findings).get("savings_goal_infeasible")
    if finding is None:
        return None

    data = finding.data
    required = data["required"]
    available = max(data["available"], 0.0)
    shortfall = required - available
    feasible_months = data.get("feasible_months") or 0

    extend = Option(
        "extend_timeline",
        "Kéo dài thời hạn",
        pros=(
            (
                f"Không phải đổi thói quen chi tiêu; cần khoảng {feasible_months} tháng "
                "thay vì thời hạn hiện tại",
            )
            if feasible_months
            else ("Không phải đổi thói quen chi tiêu",)
        ),
        cons=("Đạt mục tiêu muộn hơn dự định",),
        score=3.0 if feasible_months else 0.0,
    )
    cut = Option(
        "cut_expenses",
        "Giảm chi tiêu",
        pros=(f"Giữ đúng thời hạn nếu cắt được {format_vnd(shortfall)}/tháng",),
        cons=("Đòi hỏi thay đổi thói quen và duy trì được lâu dài",),
        score=2.0,
    )
    earn = Option(
        "increase_income",
        "Tăng thu nhập",
        pros=("Giữ nguyên mức sống mà vẫn đạt mục tiêu",),
        cons=("Khó thực hiện ngay, kết quả không chắc chắn theo thời gian",),
        score=1.0,
    )

    cut_share = shortfall / facts.monthly_expense if facts.monthly_expense > 0 else 1.0
    if cut_share <= MAX_REASONABLE_EXPENSE_CUT:
        chosen = "cut_expenses"
        reason = (
            f"Chỉ cần cắt {format_vnd(shortfall)}/tháng, tương đương "
            f"{cut_share * 100:.0f}% chi tiêu hiện tại — vẫn nằm trong mức "
            "điều chỉnh được mà giữ nguyên thời hạn."
        )
        options = (cut, extend, earn)
    elif feasible_months:
        chosen = "extend_timeline"
        reason = (
            f"Muốn giữ thời hạn thì phải cắt {cut_share * 100:.0f}% chi tiêu — "
            f"quá sâu để duy trì. Kéo dài lên khoảng {feasible_months} tháng là "
            "phương án thực tế hơn."
        )
        options = (extend, cut, earn)
    else:
        chosen = "increase_income"
        reason = (
            "Dòng tiền hiện tại không đủ để tích lũy dù kéo dài thời hạn, nên "
            "tăng thu nhập là điều kiện cần trước khi bàn tới mục tiêu này."
        )
        options = (earn, cut, extend)

    return TradeOff(
        "goal_recovery",
        "Mục tiêu chưa khả thi — điều chỉnh theo hướng nào?",
        options,
        chosen,
        reason,
    )


def analyse(facts: Facts, findings: list[rules.Finding]) -> list[TradeOff]:
    """Run every trade-off that applies to this situation.

    Returns:
        The decisions worth showing, most consequential first. Empty when there is
        nothing to weigh — a user with no debt and no goal has no trade-off, and
        inventing one to fill the section would be padding.
    """
    candidates = (
        _goal_recovery(facts, findings),
        _debt_versus_investing(facts, findings),
        _avalanche_versus_snowball(facts),
    )
    return [t for t in candidates if t is not None]


def codes(items: list[TradeOff]) -> list[str]:
    """Log-safe projection: ``decision=choice`` pairs, no amounts."""
    return [f"{t.code}={t.chosen}" for t in items]
