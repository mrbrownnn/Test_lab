"""Hồ sơ tài chính + kho phiên — KHÔNG SỬA.

Toàn bộ "trí nhớ" của service nằm ở đây.

╔══════════════════════════════════════════════════════════════════════════╗
║ RỦI RO ĐÃ BIẾT — cố ý để nguyên ở Level 1                                ║
║ SESSIONS là một dict trong RAM của process này:                          ║
║   • redeploy   → mất sạch hồ sơ của mọi người dùng                       ║
║   • 2 replica  → state tách đôi, mỗi lần hỏi ra một kết quả khác          ║
║ Block 5 sẽ bắt bạn CHỨNG MINH điều thứ nhất rồi ghi vào RUNBOOK.md.      ║
║ Cách sửa (Postgres/Redis) là nội dung của Level 2.                       ║
╚══════════════════════════════════════════════════════════════════════════╝
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .categories import normalize_category

DEFAULT_PROFILE: Dict[str, Any] = {
    "monthly_income": 0,
    "dependants": 0,
    "expenses": {},
    "debts": [],
}

# session_id → {"profile": {...}, "budget": {...}, "savings": {...}, "debt": {...}}
SESSIONS: Dict[str, Dict[str, Any]] = {}


def get_session(session_id: str) -> Dict[str, Any]:
    """Lấy phiên theo id, tạo mới nếu chưa có.

    Args:
        session_id: Mã phiên do client giữ trong localStorage.

    Returns:
        dict có 4 khóa ``profile``, ``budget``, ``savings``, ``debt``. Ba khóa
        sau bằng None cho tới khi analyst tương ứng chạy xong.
    """
    session = SESSIONS.get(session_id)
    if session is None:
        # dict(...) chứ không gán thẳng DEFAULT_PROFILE: gán thẳng thì mọi phiên
        # dùng chung MỘT dict, và người dùng A thấy nợ của người dùng B.
        session = {"profile": dict(DEFAULT_PROFILE), "budget": None, "savings": None, "debt": None}
        session["profile"]["expenses"] = {}
        session["profile"]["debts"] = []
        SESSIONS[session_id] = session
    return session


def update_profile(
    profile: Dict[str, Any],
    *,
    monthly_income: Optional[float] = None,
    dependants: Optional[int] = None,
    expenses: Optional[Dict[str, float]] = None,
    add_debts: Optional[List[dict]] = None,
    remove_debts: Optional[List[str]] = None,
) -> List[str]:
    """Vá hồ sơ tài chính tại chỗ và mô tả những gì đã đổi.

    Ba ngữ nghĩa dưới đây là cố ý, vì model gọi hàm này nhiều lần với thông tin
    **từng phần** — người ta khai báo tài chính dần dần qua hội thoại::

        expenses      MERGE   nói "tiền ăn 300" không được làm bay tiền nhà
        add_debts     APPEND  thêm khoản vay thứ hai không được xóa khoản đầu
        remove_debts  khớp tên KHÔNG phân biệt hoa thường

    Args:
        profile: Hồ sơ bị sửa TẠI CHỖ. Đây là dict nằm trong ``SESSIONS``.
        monthly_income: Thu nhập hàng tháng mới. None nghĩa là không đụng tới.
        dependants: Số người phụ thuộc. None nghĩa là không đụng tới.
        expenses: Các khoản chi cần gộp vào. Key được chuẩn hóa qua
            ``normalize_category``; hai key cùng quy về một category thì cộng lại.
        add_debts: Các khoản nợ cần THÊM. Mỗi phần tử là dict có ``name``,
            ``amount``, ``interest_rate``, ``min_payment``.
        remove_debts: Tên các khoản nợ cần xóa, khớp không phân biệt hoa thường.

    Returns:
        Danh sách mô tả thay đổi, ví dụ ``["income=$8,000", "expenses:Food"]``.
        Không có gì đổi thì trả ``["no-op"]``.

        Chuỗi này chứa GIÁ TRỊ nên chỉ được trả về cho chính người dùng, không
        được đưa vào log — xem ``orchestrator.run_turn``.
    """
    changes: List[str] = []

    if monthly_income is not None:
        profile["monthly_income"] = float(monthly_income)
        changes.append(f"income=${float(monthly_income):,.0f}")

    if dependants is not None:
        profile["dependants"] = int(dependants)
        changes.append(f"dependants={int(dependants)}")

    if expenses:
        merged = dict(profile.get("expenses") or {})
        normalized: Dict[str, float] = {}
        for key, value in expenses.items():
            canonical = normalize_category(key)
            normalized[canonical] = normalized.get(canonical, 0.0) + float(value or 0)
        merged.update(normalized)
        profile["expenses"] = merged
        changes.append("expenses:" + ",".join(sorted(normalized)))

    if add_debts:
        existing = list(profile.get("debts") or [])
        for d in add_debts:
            existing.append(
                {
                    "name": str(d.get("name", "Debt")),
                    "amount": float(d.get("amount", 0) or 0),
                    "interest_rate": float(d.get("interest_rate", 0) or 0),
                    "min_payment": (
                        float(d["min_payment"]) if d.get("min_payment") is not None else None
                    ),
                }
            )
        profile["debts"] = existing
        changes.append(f"+{len(add_debts)} debt")

    if remove_debts:
        targets = {n.strip().lower() for n in remove_debts if n}
        before = len(profile.get("debts") or [])
        profile["debts"] = [
            d for d in (profile.get("debts") or [])
            if str(d.get("name", "")).strip().lower() not in targets
        ]
        removed = before - len(profile["debts"])
        if removed:
            changes.append(f"-{removed} debt")

    return changes or ["no-op"]
