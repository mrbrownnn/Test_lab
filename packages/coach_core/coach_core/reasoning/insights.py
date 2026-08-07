"""Layer 4 — Insight engine: conclusions, not readouts.

The difference this layer exists to make:

    readout   "Nợ: 300.000.000đ"
    insight   "Tổng nợ đang bằng khoảng 1,3 năm thu nhập — nên ưu tiên
               giảm nợ trước khi nghĩ tới đầu tư."

The first is something the user already knew; they typed it. The second is the
reason they asked. A number becomes an insight when it is compared against
something — a threshold, another number, or a goal.

Every sentence here is built from a Layer 2 finding, which means every claim is
traceable to a rule and a number. Nothing is invented, and nothing arrives from
the model.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from coach_core.agent.money import format_vnd

from . import rules
from .facts import Facts

# Lower sorts first. Insights are read top to bottom, so this is the order in
# which the user should worry about things.
PRIORITY = {rules.CRITICAL: 0, rules.WARNING: 1, rules.INFO: 2}


@dataclass(frozen=True)
class Insight:
    """One actionable conclusion.

    Attributes:
        code: The finding code it came from — stable, loggable, testable.
        priority: 0 first. Derived from the finding's severity.
        text: The sentence the user reads.
        action: The single thing to do about it, or empty when it is just context.
    """

    code: str
    priority: int
    text: str
    action: str = ""


def _pct(value: float) -> str:
    return f"{value * 100:.0f}%"


def _cash_flow_negative(f: Facts, d: dict) -> Insight:
    return Insight(
        "cash_flow_negative",
        0,
        f"Chi tiêu {format_vnd(d['expense'])}/tháng đang vượt thu nhập "
        f"{format_vnd(d['income'])}/tháng, thiếu hụt {format_vnd(d['gap'])} mỗi tháng. "
        "Mọi kế hoạch tiết kiệm hay đầu tư đều vô nghĩa cho tới khi dòng tiền dương trở lại.",
        "Cắt giảm chi tiêu hoặc tăng thu nhập để bù khoản thiếu hụt này trước.",
    )


def _obligations_exceed_income(f: Facts, d: dict) -> Insight:
    return Insight(
        "obligations_exceed_income",
        0,
        f"Chi phí sinh hoạt {format_vnd(d['expense'])} cộng khoản trả nợ tối thiểu "
        f"{format_vnd(d['min_payment'])} đã vượt thu nhập {format_vnd(d['income'])} "
        f"mỗi tháng, thiếu {format_vnd(d['gap'])}. Đây là hai khoản không cắt được "
        "bằng cách sắp xếp lại ngân sách, nên phải xử lý trực tiếp.",
        "Đàm phán giãn nợ hoặc giảm khoản trả tối thiểu, đồng thời cắt chi tiêu "
        "hoặc tăng thu nhập để bù phần thiếu hụt.",
    )


def _debt_service_ratio_high(f: Facts, d: dict) -> Insight:
    return Insight(
        "debt_service_ratio_high",
        0,
        f"Riêng khoản trả nợ tối thiểu đã chiếm {_pct(d['ratio'])} thu nhập "
        f"(ngưỡng an toàn là {_pct(d['limit'])}). Dòng tiền gần như không còn chỗ "
        "để chịu một cú sốc bất ngờ.",
        "Ưu tiên giảm dư nợ hoặc đàm phán lại kỳ hạn để kéo khoản trả hàng tháng xuống.",
    )


def _debt_to_income_high(f: Facts, d: dict) -> Insight:
    return Insight(
        "debt_to_income_high",
        1,
        f"Tổng nợ {format_vnd(d['total_debt'])} bằng khoảng "
        f"{d['years_of_income']:.1f} năm thu nhập. Đây là khoản lớn so với khả năng "
        "trả hiện tại, nên xử lý nợ cần đứng trước tích lũy tài sản.",
        "Đặt trả nợ làm mục tiêu chính trong giai đoạn đầu của kế hoạch.",
    )


def _debt_before_investing(f: Facts, d: dict) -> Insight:
    return Insight(
        "debt_before_investing",
        1,
        f"Khoản nợ lãi cao nhất đang ở mức {d['rate']:.1f}%/năm, cao hơn mức sinh lời "
        f"kỳ vọng khi đầu tư ({d['expected_return']:.1f}%/năm). Trả bớt nợ là khoản "
        "'lãi' chắc chắn, còn đầu tư thì không.",
        "Dồn phần tiền dư vào khoản nợ lãi cao nhất thay vì đầu tư song song.",
    )


def _emergency_fund_target(f: Facts, d: dict) -> Insight:
    return Insight(
        "emergency_fund_target",
        2,
        f"Với chi tiêu {format_vnd(d['monthly_expense'])}/tháng, quỹ khẩn cấp nên ở "
        f"mức {format_vnd(d['amount'])} — tương đương {d['months']} tháng chi phí.",
        "Xây quỹ khẩn cấp trước khi bắt đầu đầu tư.",
    )


def _savings_goal_infeasible(f: Facts, d: dict) -> Insight:
    reachable = d.get("feasible_months") or 0
    tail = (
        f"Với dòng tiền còn lại, mục tiêu này cần khoảng {reachable} tháng."
        if reachable
        else "Với dòng tiền hiện tại thì mục tiêu này chưa thể đạt được."
    )
    return Insight(
        "savings_goal_infeasible",
        0,
        f"Mục tiêu {format_vnd(d['goal'])} trong {d['months']} tháng đòi hỏi để ra "
        f"{format_vnd(d['required'])}/tháng, trong khi dòng tiền còn lại chỉ khoảng "
        f"{format_vnd(max(d['available'], 0))}/tháng. {tail}",
        "Chọn một trong ba: kéo dài thời hạn, giảm chi tiêu, hoặc hạ mục tiêu xuống.",
    )


def _savings_goal_feasible(f: Facts, d: dict) -> Insight:
    return Insight(
        "savings_goal_feasible",
        2,
        f"Mục tiêu {format_vnd(d['goal'])} trong {d['months']} tháng là khả thi: cần "
        f"{format_vnd(d['required'])}/tháng, dòng tiền còn lại khoảng "
        f"{format_vnd(max(d['available'], 0))}/tháng.",
        "Tự động hóa khoản chuyển tiết kiệm ngay sau ngày nhận lương.",
    )


def _savings_goal_undated(f: Facts, d: dict) -> Insight:
    reachable = d.get("feasible_months") or 0
    if not reachable:
        return Insight(
            "savings_goal_undated",
            1,
            f"Mục tiêu {format_vnd(d['goal'])} chưa có thời hạn, và dòng tiền hiện tại "
            "chưa dư ra đồng nào để tích lũy.",
            "Xác định thời hạn mong muốn và tạo khoản dư hàng tháng trước đã.",
        )
    return Insight(
        "savings_goal_undated",
        2,
        f"Mục tiêu {format_vnd(d['goal'])} chưa có thời hạn. Với mức dư "
        f"{format_vnd(d['available'])}/tháng thì cần khoảng {reachable} tháng.",
        "Chốt một thời hạn để kế hoạch có mốc theo dõi.",
    )


_BUILDERS: dict[str, Callable[[Facts, dict], Insight]] = {
    "cash_flow_negative": _cash_flow_negative,
    "obligations_exceed_income": _obligations_exceed_income,
    "debt_service_ratio_high": _debt_service_ratio_high,
    "debt_to_income_high": _debt_to_income_high,
    "debt_before_investing": _debt_before_investing,
    "emergency_fund_target": _emergency_fund_target,
    "savings_goal_infeasible": _savings_goal_infeasible,
    "savings_goal_feasible": _savings_goal_feasible,
    "savings_goal_undated": _savings_goal_undated,
}


def derive(facts: Facts, findings: list[rules.Finding]) -> list[Insight]:
    """Turn findings into conclusions, most urgent first.

    Args:
        facts: The Layer 1 view.
        findings: Layer 2 output.

    Returns:
        Insights sorted by priority. A finding with no builder is skipped rather
        than rendered as a raw code — an unexplained code in the middle of advice
        is worse than saying nothing.
    """
    out: list[Insight] = []
    for finding in findings:
        builder: Callable[[Facts, dict], Insight] | None = _BUILDERS.get(finding.code)
        if builder is None:
            continue
        try:
            out.append(builder(facts, finding.data))
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            # A malformed finding must not take the whole turn down; the user
            # still gets the other insights.
            continue
    out.sort(key=lambda i: i.priority)
    return out


def codes(items: list[Insight]) -> list[str]:
    """Log-safe projection: codes only, never the sentences (they contain amounts)."""
    return [i.code for i in items]
