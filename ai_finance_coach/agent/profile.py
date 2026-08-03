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
from .money import dinh_dang

DEFAULT_PROFILE: Dict[str, Any] = {
    "monthly_income": 0,
    "dependants": 0,
    "expenses": {},
    "debts": [],
    # Mục tiêu tiết kiệm. Không có hai trường này thì "tôi muốn tiết kiệm 100
    # triệu" chỉ sống trong lịch sử hội thoại — và biến mất khi lịch sử bị cắt
    # bớt, đúng lúc người dùng hỏi "kế hoạch của tôi đâu".
    "savings_goal": 0,
    "goal_months": 0,
}

# session_id → {"profile": {...}, "budget": {...}, "savings": {...}, "debt": {...}}
SESSIONS: Dict[str, Dict[str, Any]] = {}


def _phien_moi() -> Dict[str, Any]:
    """Dựng một phiên trắng.

    ``dict(...)`` chứ không gán thẳng ``DEFAULT_PROFILE``: gán thẳng thì mọi phiên
    dùng chung MỘT dict, và người dùng A thấy nợ của người dùng B.
    """
    session: Dict[str, Any] = {
        "profile": dict(DEFAULT_PROFILE),
        "budget": None,
        "savings": None,
        "debt": None,
        # ── hội thoại nhiều lượt ──
        "history": [],      # [{"role": "user"|"assistant", "content": str}]
        "intent": None,     # intent PHÂN TÍCH gần nhất, xem agent/conversation.py
        "last_seen": None,  # mốc hoạt động cuối, để tính hết hạn
    }
    session["profile"]["expenses"] = {}
    session["profile"]["debts"] = []
    return session


def get_session(session_id: str, bay_gio: Optional[float] = None) -> Dict[str, Any]:
    """Lấy phiên theo id, tạo mới nếu chưa có hoặc đã hết hạn.

    Args:
        session_id: Mã phiên do client giữ trong localStorage.
        bay_gio: Mốc thời gian để tính hết hạn. Mặc định là hiện tại; tham số này
            tồn tại để test tua nhanh đồng hồ mà không phải chờ 30 phút thật.

    Returns:
        dict gồm ``profile``, ``budget``, ``savings``, ``debt``, ``history``,
        ``intent``, ``last_seen``.

    Lưu ý:
        Phiên im lặng quá ``SESSION_TIMEOUT_S`` được dựng lại từ đầu — mất cả hồ
        sơ, lịch sử lẫn intent. Đó là chủ ý: "xin chào" của hôm sau không nên bị
        dính vào kế hoạch trả nợ của hôm trước.
    """
    # Import tại chỗ: conversation.py cần settings, còn profile.py được nạp rất
    # sớm trong chuỗi import của agent — vòng import sẽ hình thành nếu đưa lên đầu.
    from .conversation import het_han

    session = SESSIONS.get(session_id)
    if session is None or het_han(session, bay_gio):
        session = _phien_moi()
        SESSIONS[session_id] = session
    return session


def update_profile(
    profile: Dict[str, Any],
    *,
    monthly_income: Optional[float] = None,
    dependants: Optional[int] = None,
    savings_goal: Optional[float] = None,
    goal_months: Optional[int] = None,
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
        changes.append(f"income={dinh_dang(float(monthly_income))}")

    if dependants is not None:
        profile["dependants"] = int(dependants)
        changes.append(f"dependants={int(dependants)}")

    if savings_goal is not None:
        profile["savings_goal"] = float(savings_goal)
        changes.append(f"savings_goal={dinh_dang(float(savings_goal))}")

    if goal_months is not None:
        profile["goal_months"] = int(goal_months)
        changes.append(f"goal_months={int(goal_months)}")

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
