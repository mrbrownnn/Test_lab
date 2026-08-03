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


# ─── Router: model quyết định làm gì với câu của người dùng ────────────────
class RouterDecision(BaseModel):
    action: Literal["update_profile", "budget", "savings", "debt", "full", "reply"] = Field(
        ..., description="Hành động cần thực hiện"
    )
    reply: str = Field("", description="Câu trả lời ngắn cho người dùng, 1-2 câu")
    monthly_income: Optional[float] = Field(None, description="Thu nhập hàng tháng, USD")
    dependants: Optional[int] = Field(None, description="Số người phụ thuộc")
    expenses: Optional[dict] = Field(None, description="Map category → số tiền/tháng")
    add_debts: Optional[List[dict]] = Field(
        None, description="Khoản nợ cần THÊM: name, amount, interest_rate, min_payment"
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
