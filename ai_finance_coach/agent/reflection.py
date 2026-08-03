"""Tự kiểm câu trả lời trước khi gửi — KHÔNG SỬA.

Reflection trả lời đúng một câu hỏi: **đã xong thật chưa, hay chỉ đang tưởng là
xong?** Nếu chưa, orchestrator quay lại planner thay vì gửi đi.

VÌ SAO LÀM BẰNG CODE, KHÔNG GỌI MODEL

Cách phổ biến là hỏi model "câu trả lời này ổn chưa?". Ba vấn đề:

1. Gấp đôi chi phí. Mỗi lượt tốn thêm một lệnh gọi, mà lượt nào cũng phải kiểm.
2. Model chấm bài của chính nó. Nó vừa viết "Đã cập nhật thông tin" xong, hỏi
   lại nó thì phần lớn thời gian nó trả lời "ổn rồi".
3. Không tất định. Cùng một câu trả lời, hai lần kiểm ra hai kết quả.

Năm phép kiểm dưới đây đều so state với steps — dữ liệu ta đã có sẵn. Không tốn
token, không bập bênh, và test được offline.
"""

from __future__ import annotations

import re
from typing import Optional

from . import slots

# Câu chỉ xác nhận đã ghi nhận, không mang kết quả nào.
_CHI_XAC_NHAN = re.compile(
    r"^\s*(đã\s+(cập nhật|ghi nhận|lưu|nhận)"
    r"|cảm ơn[^.]{0,40}(đã\s+)?(chia sẻ|cung cấp|cho biết)"
    r"|mình\s+đã\s+ghi|tôi\s+đã\s+ghi)",
    re.I,
)

# Lời hứa không kèm hành động.
_HUA_SUONG = re.compile(
    r"(tôi|mình)\s+sẽ\s+(giúp|lập|phân tích|tính|xem|dùng|hỗ trợ)"
    r"|để\s+(tôi|mình)\s+(phân tích|tính|xem|lập)",
    re.I,
)

_TOOL_PHAN_TICH = frozenset({"budget", "savings", "debt"})


class KetQua:
    """Kết quả một lần tự kiểm.

    Attributes:
        dat: True nếu câu trả lời được phép gửi đi.
        ly_do: Mã lỗi ngắn, dùng cho log và để nhắc planner ở vòng sau.
        goi_y: Câu mô tả cho planner biết cần làm gì tiếp.
    """

    def __init__(self, dat: bool, ly_do: str = "", goi_y: str = ""):
        self.dat = dat
        self.ly_do = ly_do
        self.goi_y = goi_y

    def __repr__(self) -> str:  # pragma: no cover - chỉ để debug
        return f"KetQua(dat={self.dat}, ly_do={self.ly_do!r})"


DAT = KetQua(True)


def kiem_tra(
    *,
    intent: Optional[str],
    steps: list[dict],
    profile: dict,
    reply: str,
    co_tom_tat: bool,
    hoi_them: bool,
    mo_khoa: str = "",
    co_tien_trong_cau: bool = False,
) -> KetQua:
    """Xét xem lượt này đã hoàn thành chưa.

    Args:
        intent: Workflow đang hoạt động, None nếu chỉ trò chuyện.
        steps: Nhật ký các bước đã chạy trong lượt.
        profile: Hồ sơ tài chính sau khi đã cập nhật.
        reply: Câu trả lời dự định gửi.
        co_tom_tat: Đã dựng được tóm tắt kết quả từ analyst chưa.
        hoi_them: Planner có chủ động hỏi thêm dữ liệu không.
        mo_khoa: Workflow mà dữ kiện vừa nhận đã mở khóa, rỗng nếu không có.
        co_tien_trong_cau: Câu gốc của người dùng có chứa số tiền không.

    Returns:
        ``KetQua``. ``dat=False`` nghĩa là chưa được gửi — quay lại planner.
    """
    da_chay = {s.get("name") for s in steps}

    # 0a. Người dùng vừa đưa CON SỐ TÀI CHÍNH mà lượt này không ghi nhận gì và
    #     không chạy gì — chỉ hỏi lại thứ họ vừa nói. Đây là kiểu hỏng khó chịu
    #     nhất, và nó không phụ thuộc vào việc model có trích xuất được hay không:
    #     ta tự tìm số tiền trong câu gốc.
    if (co_tien_trong_cau and not (da_chay & _TOOL_PHAN_TICH)
            and "update_profile" not in da_chay):
        return KetQua(
            False, "hoi_lai_thu_vua_noi",
            "Người dùng vừa đưa số liệu tài chính. Trích xuất chúng vào hồ sơ "
            "rồi chạy tool, đừng hỏi họ xác nhận lại thứ vừa nói.",
        )

    # 0. Vừa nhận dữ kiện đủ để chạy một workflow mà không chạy gì cả.
    #    Người dùng nói "tôi muốn tiết kiệm 1 tỷ, thu nhập 20 triệu" rồi nhận
    #    lại đúng một câu hỏi là hỏng — họ vừa đưa số liệu và không được gì.
    if mo_khoa and not (da_chay & _TOOL_PHAN_TICH):
        return KetQua(
            False, "du_de_giup_ma_khong_giup",
            f"Dữ kiện vừa nhận đã đủ chạy {mo_khoa}. Chạy đi rồi hãy hỏi thêm.",
        )

    # 1. Hỏi thêm dữ liệu là một kết thúc HỢP LỆ — nhưng chỉ khi thật sự còn
    #    thiếu. Hỏi lại thứ đã có trong hồ sơ là lỗi nặng nhất của một chatbot.
    if hoi_them:
        if intent and not slots.con_thieu(intent, profile):
            return KetQua(
                False, "hoi_lai_thu_da_biet",
                f"Hồ sơ đã đủ dữ liệu cho {intent}. Chạy tool {intent}, đừng hỏi thêm.",
            )
        return DAT

    # 2. Workflow đang dở mà chưa chạy tool nào của nó.
    if intent and slots.du_dieu_kien(intent, profile):
        can = {"budget", "savings", "debt"} if intent == "full" else {intent}
        thieu = can - da_chay
        if thieu:
            return KetQua(
                False, "workflow_chua_xong",
                f"Đủ dữ liệu nhưng chưa chạy: {', '.join(sorted(thieu))}.",
            )

    # 3. Câu trả lời chỉ là lời xác nhận, không mang kết quả nào.
    if not co_tom_tat and _CHI_XAC_NHAN.search(reply or ""):
        return KetQua(
            False, "chi_la_xac_nhan",
            "Câu trả lời mới chỉ xác nhận đã ghi nhận. Người dùng cần KẾT QUẢ.",
        )

    # 4. Hứa mà không làm.
    if not co_tom_tat and _HUA_SUONG.search(reply or ""):
        return KetQua(
            False, "hua_suong",
            "Câu trả lời hứa sẽ làm nhưng không gọi tool nào. Gọi tool đi.",
        )

    # 5. Đã chạy tool phân tích nhưng không dựng được tóm tắt — người dùng sẽ
    #    thấy một câu trống rỗng trong khi ta vừa trả tiền cho lệnh gọi đó.
    if (da_chay & _TOOL_PHAN_TICH) and not co_tom_tat and not (reply or "").strip():
        return KetQua(False, "ket_qua_rong", "Tool đã chạy nhưng không có gì để nói.")

    return DAT
