"""Slot filling: mỗi workflow cần biết gì trước khi chạy — KHÔNG SỬA.

Không có tầng này thì hội thoại đứt ở đúng chỗ khó chịu nhất::

    người dùng: "lên kế hoạch giùm tôi"
    bot:        "chi tiêu hàng tháng của bạn bao nhiêu?"
    người dùng: "4 triệu"
    bot:        "Cảm ơn, tôi sẽ dùng thông tin này để giúp bạn."   ← rồi dừng
    người dùng: "rồi kế hoạch của tao đâu"

Bot hỏi một thứ, nhận được thứ đó, rồi quên mất mình hỏi để làm gì. Người dùng
phải tự nhắc lại yêu cầu ban đầu — đúng thứ mà cả tầng ngữ cảnh sinh ra để tránh.

BA VIỆC FILE NÀY LÀM

    con_thieu()      workflow này còn thiếu dữ liệu gì
    du_dieu_kien()   đã đủ để chạy chưa
    mo_ta_slot()     gọi tên slot bằng tiếng người, để đưa vào prompt

Bên gọi (``orchestrator``) dùng chúng để quyết định: sau khi cập nhật hồ sơ, nếu
workflow đang dở đã đủ dữ liệu thì CHẠY LUÔN trong cùng lượt đó, không bắt người
dùng gõ thêm một câu nữa.
"""

from __future__ import annotations

from typing import Any

# ═══════════════════════════════════════════════════════════════════════════
# HAI MỨC SLOT — đây là chỗ quyết định chatbot có biến thành biểu mẫu hay không
# ═══════════════════════════════════════════════════════════════════════════
#
# TỐI THIỂU: đủ để nói được MỘT ĐIỀU CÓ ÍCH. Thiếu thì mới được phép hỏi.
# TỐI ƯU:    có thì lời khuyên sắc hơn, không có vẫn trả lời được.
#
# Vì sao phải tách:
#
#     người dùng: "tiết kiệm 1 tỷ, nợ 200 triệu, lãi 6.5%, thu nhập 20 triệu"
#     bot:        "cho tôi biết khoản trả tối thiểu"        ← rồi dừng
#
# Người dùng vừa đưa bốn con số và không nhận lại được gì. Gộp mọi slot vào một
# danh sách "bắt buộc" là biến trợ lý thành biểu mẫu khảo sát: hỏi cho đủ rồi
# mới chịu trả lời. Với thu nhập 20 triệu ta đã nói được về tỉ lệ tiết kiệm,
# thứ tự ưu tiên trả nợ, thời gian ước tính — hỏi thêm là để TỐI ƯU, không phải
# để BẮT ĐẦU.
#
# Thứ tự trong danh sách là thứ tự nên hỏi. Bot chỉ hỏi MỘT slot mỗi lượt.
SLOT_TOI_THIEU: dict[str, list[str]] = {
    "savings": ["monthly_income"],
    "budget": ["expenses"],
    "debt": ["debts"],
    "full": ["monthly_income"],
}

SLOT_TOI_UU: dict[str, list[str]] = {
    "savings": ["expenses", "savings_goal", "goal_months"],
    "budget": ["monthly_income"],
    "debt": ["monthly_income", "expenses"],
    "full": ["expenses", "debts"],
}

# Giữ tên cũ cho code đã tham chiếu tới nó.
SLOT_BAT_BUOC = SLOT_TOI_THIEU

_MO_TA = {
    "monthly_income": "thu nhập hàng tháng",
    "expenses": "chi tiêu hàng tháng",
    "savings_goal": "mục tiêu tiết kiệm",
    "goal_months": "thời hạn muốn đạt mục tiêu",
    "debts": "các khoản nợ",
}


def _da_co(profile: dict, slot: str) -> bool:
    """Slot này đã có dữ liệu dùng được chưa?

    Số 0 và tập rỗng đều tính là CHƯA có: thu nhập 0 không phải một câu trả lời,
    nó là giá trị mặc định của hồ sơ trắng.
    """
    gia_tri: Any = profile.get(slot)
    if isinstance(gia_tri, (dict, list)):
        return len(gia_tri) > 0
    return bool(gia_tri)


def con_thieu(intent: str, profile: dict) -> list[str]:
    """Slot TỐI THIỂU còn thiếu — thiếu cái này thì chưa nói được gì có ích.

    Args:
        intent: ``"savings"``, ``"budget"``, ``"debt"`` hoặc ``"full"``.
        profile: Hồ sơ tài chính hiện tại.

    Returns:
        Danh sách tên slot, theo thứ tự nên hỏi. Rỗng nghĩa là đã đủ để chạy.

    Examples:
        >>> con_thieu("savings", {"monthly_income": 0})
        ['monthly_income']
        >>> con_thieu("savings", {"monthly_income": 8000000})
        []
    """
    return [s for s in SLOT_TOI_THIEU.get(intent, []) if not _da_co(profile, s)]


def co_the_tot_hon(intent: str, profile: dict) -> list[str]:
    """Slot TỐI ƯU còn thiếu — có thêm thì lời khuyên sắc hơn.

    Dùng cho câu hỏi đuôi *"để tối ưu hơn, bạn cho tôi biết..."* — hỏi SAU khi
    đã đưa ra giá trị, không phải hỏi thay cho việc đưa ra giá trị.

    Examples:
        >>> co_the_tot_hon("savings", {"monthly_income": 8000000})
        ['expenses', 'savings_goal', 'goal_months']
    """
    return [s for s in SLOT_TOI_UU.get(intent, []) if not _da_co(profile, s)]


def du_dieu_kien(intent: str, profile: dict) -> bool:
    """Đã đủ để nói được điều gì có ích chưa?

    Đây KHÔNG phải "đã có đủ mọi thứ chưa". Chờ đủ mọi thứ mới trả lời là biến
    trợ lý thành biểu mẫu — xem chú thích ở đầu file.
    """
    return intent in SLOT_TOI_THIEU and not con_thieu(intent, profile)


def mo_ta_slot(slot: str) -> str:
    """Tên slot bằng tiếng người, để nhét vào prompt hoặc câu hỏi."""
    return _MO_TA.get(slot, slot)


def mo_ta_con_thieu(intent: str, profile: dict) -> str:
    """Một dòng mô tả tình trạng thu thập, dùng cho prompt của router.

    Returns:
        Chuỗi rỗng nếu intent không có slot nào cần, ngược lại là mô tả đã/còn.

    Examples:
        >>> mo_ta_con_thieu("budget", {"monthly_income": 8000000, "expenses": {}})
        'workflow=budget | đã có: thu nhập hàng tháng | còn thiếu: chi tiêu hàng tháng'
    """
    can = SLOT_BAT_BUOC.get(intent)
    if not can:
        return ""
    thieu = con_thieu(intent, profile)
    da_co = [s for s in can if s not in thieu]

    phan = [f"workflow={intent}"]
    if da_co:
        phan.append("đã có: " + ", ".join(mo_ta_slot(s) for s in da_co))
    if thieu:
        phan.append("còn thiếu: " + ", ".join(mo_ta_slot(s) for s in thieu))
    else:
        phan.append("ĐỦ DỮ LIỆU — chạy ngay, đừng hỏi thêm")
    return " | ".join(phan)


def cau_hoi_toi_uu(intent: str, profile: dict) -> str:
    """Một câu hỏi đuôi, hỏi tối đa HAI slot tối ưu còn thiếu.

    Returns:
        Chuỗi rỗng nếu không thiếu gì. Ngược lại là câu mời bổ sung, đặt SAU
        phần kết quả.

    Lưu ý:
        Tối đa hai thứ. Liệt kê bốn thứ cần bổ sung ngay dưới một kế hoạch là
        làm người đọc thấy kế hoạch đó chưa dùng được — ngược hẳn ý định.
    """
    thieu = co_the_tot_hon(intent, profile)[:2]
    if not thieu:
        return ""
    ten = " và ".join(mo_ta_slot(s) for s in thieu)
    return f"Để tối ưu hơn, bạn cho mình biết thêm {ten} nhé."


# Dữ kiện nào vừa được khai thì gợi ý workflow nào.
#
# Người dùng nói "tôi muốn tiết kiệm 1 tỷ" là họ xin một kế hoạch, không phải xin
# lưu một con số. Thiếu bảng này thì planner ghi nhận mục tiêu rồi hỏi tiếp thời
# hạn — và người dùng nhận lại đúng một câu hỏi.
GOI_Y_TU_SLOT: dict[str, str] = {
    "savings_goal": "savings",
    "goal_months": "savings",
    "debts": "debt",
    "expenses": "budget",
}


def workflow_vua_mo_khoa(slot_vua_khai: list[str], profile: dict) -> str:
    """Dữ kiện vừa khai có mở khóa được workflow nào không?

    Args:
        slot_vua_khai: Tên các trường vừa được ghi vào hồ sơ ở lượt này.
        profile: Hồ sơ SAU khi đã ghi.

    Returns:
        Tên workflow nên chạy ngay, hoặc chuỗi rỗng nếu chưa đủ.

    Examples:
        >>> workflow_vua_mo_khoa(["savings_goal"], {"monthly_income": 20000000})
        'savings'
        >>> workflow_vua_mo_khoa(["savings_goal"], {"monthly_income": 0})
        ''
    """
    for slot in slot_vua_khai:
        wf = GOI_Y_TU_SLOT.get(slot)
        if wf and du_dieu_kien(wf, profile):
            return wf
    return ""
