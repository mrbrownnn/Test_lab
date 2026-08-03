"""Schema đầu ra — KHÔNG SỬA.

Model trả về text. Pydantic biến text đó thành dữ liệu dùng được, và **ném lỗi
khi nó không đúng hình**. Bước validate này chính là ranh giới giữa "AI demo" và
"AI service": demo tin model, service kiểm model.

``model_json_schema()`` của pydantic được nhồi thẳng vào prompt (xem prompts.py),
nên schema chỉ khai báo một lần và không bao giờ lệch với thứ ta yêu cầu model trả.
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field


# ─── Planner: model quyết định BƯỚC TIẾP THEO, không quyết định "trả lời gì" ──
#
# Đây là khác biệt cốt lõi so với một router thường. Router chọn một nhãn rồi
# backend tự suy ra phải làm gì. Planner nói thẳng ra bước kế tiếp, nên nó có thể
# xếp NHIỀU tool trong một lượt và biết khi nào workflow đã xong.
#
# Bốn lựa chọn, không có lựa chọn thứ năm:
#     call_tools  chạy các tool trong `tools`, theo đúng thứ tự đó
#     ask_user    còn thiếu dữ liệu, hỏi ĐÚNG MỘT thứ
#     respond     đã đủ, chỉ cần trả lời bằng lời
#     finish      không còn gì để làm
class ExecutionPlan(BaseModel):
    goal: str = Field(
        "", description="Muc tieu cua nguoi dung, mot cau ngan. Vd: 'lap ke hoach tiet kiem'"
    )
    next: Literal["call_tools", "ask_user", "respond", "finish"] = Field(
        ..., description="Buoc tiep theo can lam"
    )
    tools: List[Literal["budget", "savings", "debt"]] = Field(
        default_factory=list,
        description="Cac tool can goi, THEO THU TU. Chi dien khi next='call_tools'. "
                    "Co the nhieu tool trong mot luot.",
    )
    missing_slots: List[str] = Field(
        default_factory=list,
        description="Ten cac du lieu con thieu. Chi dien khi next='ask_user'.",
    )


# ─── Router: model quyết định làm gì với câu của người dùng ────────────────
class RouterDecision(BaseModel):
    action: Literal["update_profile", "budget", "savings", "debt", "full", "reply"] = Field(
        ..., description="Hành động cần thực hiện"
    )
    confidence: float = Field(
        1.0, ge=0.0, le=1.0,
        description="Độ chắc chắn 0-1 cho action vừa chọn. Dưới 0.6 nghĩa là "
                    "câu của người dùng mơ hồ và backend được phép giữ intent trước.",
    )
    follow_up: bool = Field(
        False,
        description="True nếu câu này chỉ là 'nói tiếp' cho chủ đề đang dở "
                    "(ok, tiếp đi, rồi sao, chi tiết hơn) chứ không mở chủ đề mới.",
    )
    plan: Optional[ExecutionPlan] = Field(
        None,
        description="Ke hoach xu ly luot nay. Lap ke hoach TRUOC khi tra loi: "
                    "xac dinh muc tieu, du lieu con thieu, va cac tool can goi.",
    )
    reply: str = Field("", description="Câu trả lời ngắn cho người dùng, 1-2 câu")
    monthly_income: Optional[float] = Field(
        None,
        description="Thu nhap hang thang, tinh bang DONG VIET NAM (so nguyen dong). "
                    "'10 trieu' -> 10000000, '2,4 trieu' -> 2400000, '600 nghin' -> 600000. "
                    "TUYET DOI khong quy doi sang USD.",
    )
    dependants: Optional[int] = Field(None, description="Số người phụ thuộc")
    savings_goal: Optional[float] = Field(
        None,
        description="Muc tieu tiet kiem, DONG VIET NAM. 'tiet kiem 100tr' -> 100000000",
    )
    goal_months: Optional[int] = Field(
        None, description="So thang muon dat muc tieu. 'trong 2 nam' -> 24"
    )
    expenses: Optional[dict] = Field(
        None, description="Map category -> so tien moi thang, tinh bang DONG VIET NAM"
    )
    add_debts: Optional[List[dict]] = Field(
        None,
        description="Khoan no can THEM: name, amount (DONG VIET NAM), "
                    "interest_rate (phan tram/nam), min_payment (DONG VIET NAM)",
    )
    remove_debts: Optional[List[str]] = Field(None, description="Tên khoản nợ đã trả xong")


# ─── Budget ───────────────────────────────────────────────────────────────
class SpendingCategory(BaseModel):
    category: str
    amount: float
    percentage: Optional[float] = None


class SpendingRecommendation(BaseModel):
    category: str
    recommendation: str
    potential_savings: Optional[float] = None


class BudgetAnalysis(BaseModel):
    total_expenses: float
    monthly_income: Optional[float] = None
    spending_categories: List[SpendingCategory]
    recommendations: List[SpendingRecommendation]


# ─── Savings ──────────────────────────────────────────────────────────────
class EmergencyFund(BaseModel):
    recommended_amount: float
    current_amount: Optional[float] = None
    current_status: str


class SavingsRecommendation(BaseModel):
    category: str
    amount: float
    rationale: Optional[str] = None


class SavingsStrategy(BaseModel):
    emergency_fund: EmergencyFund
    recommendations: List[SavingsRecommendation]


# ─── Debt ─────────────────────────────────────────────────────────────────
class DebtItem(BaseModel):
    name: str
    amount: float
    interest_rate: float
    min_payment: Optional[float] = None


class PayoffPlan(BaseModel):
    total_interest: float
    months_to_payoff: int
    monthly_payment: Optional[float] = None


class PayoffPlans(BaseModel):
    avalanche: PayoffPlan
    snowball: PayoffPlan


class DebtRecommendation(BaseModel):
    title: str
    description: str


class DebtReduction(BaseModel):
    total_debt: float
    debts: List[DebtItem]
    payoff_plans: PayoffPlans
    recommendations: Optional[List[DebtRecommendation]] = None
