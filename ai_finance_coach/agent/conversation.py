"""Lịch sử hội thoại, intent đang hoạt động và hạn phiên — KHÔNG SỬA.

Không có tầng này thì mỗi request là một cuộc đời riêng: người dùng nói "ok" và
service không biết "ok" cái gì, nên router rơi về trò chuyện chung và hỏi lại từ
đầu. Đó là lỗi khó chịu nhất của một chatbot, vì nó không sinh ra exception nào.

BA THỨ ĐƯỢC GIỮ LẠI GIỮA CÁC LƯỢT

    history   danh sách lượt nói, cắt còn N tin gần nhất
    intent    intent PHÂN TÍCH gần nhất, để câu follow-up bám vào
    last_seen mốc thời gian, để hết hạn thì bắt đầu lại

VÌ SAO `intent` CHỈ GHI NHỚ INTENT PHÂN TÍCH

Nếu lưu mọi action thì luồng này hỏng::

    "Tôi muốn tiết kiệm 100 triệu"  → savings          intent = savings
    "Lương 10 triệu"                → update_profile   intent = update_profile  ✗
    "Tiếp đi"                       → bám vào update_profile → vô nghĩa

Khai báo một dữ kiện tài chính không phải là đổi chủ đề. Nên `update_profile` và
`reply` không ghi đè intent — chỉ ``budget``/``savings``/``debt``/``full`` mới.

LỊCH SỬ LÀ DỮ LIỆU KHÔNG ĐÁNG TIN

Mỗi tin nhắn cũ là chuỗi do người dùng viết, và nó được nạp LẠI vào prompt ở mọi
lượt sau. Một payload gieo ở lượt 1 sẽ được đọc lại ở lượt 2, 3, 4... nên lịch sử
phải đi qua đúng quy trình như tin nhắn mới: làm sạch, quét, bọc hàng rào.
Xem ``render()`` bên dưới.
"""

from __future__ import annotations

import time
from typing import Any, Optional

from ai_finance_coach import security as sec
from ai_finance_coach.settings import HISTORY_MAX_MESSAGES, SESSION_TIMEOUT_S

# Chỉ những intent này mới được ghi nhớ và bám vào ở lượt sau.
ANALYSIS_INTENTS = frozenset({"budget", "savings", "debt", "full"})

# Câu follow-up: người dùng bảo "nói tiếp" chứ không đổi chủ đề.
# Chỉ khớp TOÀN BỘ câu, và chỉ với câu ngắn — "ok" là follow-up, còn
# "ok vậy giờ tôi muốn xem kế hoạch trả nợ" là một yêu cầu mới.
_FOLLOW_UP = frozenset({
    "ok", "oke", "okie", "okay", "k", "uk", "um", "ừ", "ừm", "uh",
    "vâng", "dạ", "đúng", "đúng rồi", "chuẩn", "được", "được rồi",
    # Trả lời CÓ cho một câu hỏi đóng của bot ("Bạn có muốn tôi... không?").
    # Thiếu nhóm này thì bot hỏi xong, người dùng đáp "có", và bot quay về
    # trò chuyện chung — đúng lỗi khó chịu nhất mà cả tầng này sinh ra để tránh.
    "có", "có chứ", "có nhé", "có ạ", "ừ có", "vâng có", "dạ có",
    "muốn", "muốn chứ", "đồng ý", "làm ơn", "cần", "cần chứ",
    "tiếp", "tiếp đi", "tiếp tục", "tiếp nào", "nói tiếp", "nói tiếp đi",
    "rồi sao", "rồi sao nữa", "sao nữa", "thế nào", "rồi thì sao",
    "chi tiết", "chi tiết hơn", "cụ thể", "cụ thể hơn", "rõ hơn", "nói rõ hơn",
    "giải thích", "giải thích thêm", "giải thích rõ hơn", "nói kỹ hơn",
    "ví dụ", "cho ví dụ", "ví dụ đi", "cho tôi ví dụ",
    "giúp tôi", "giúp tôi đi", "bạn giúp tôi đi", "giúp mình", "giúp mình đi",
    "làm đi", "làm tiếp", "làm tiếp đi", "thêm", "thêm đi", "nữa", "còn gì nữa",
    "còn cách khác không", "còn cách nào khác không", "còn cách khác",
    "có cách khác không", "cách khác", "phương án khác",
    "continue", "go on", "next", "more", "tell me more", "yes", "yeah", "sure",
})

# Câu KHÉP LẠI, không phải câu xin thêm.
#
# Spec ban đầu xếp "cảm ơn" vào follow-up. Làm đúng vậy thì một lời cảm ơn sẽ
# chạy lại full analysis — 4 lệnh gọi model, vài chục giây chờ, tiền thật — để
# trả lời một người đang định đóng máy.
#
# Nên tách thành nhóm thứ ba: KHÔNG reset hội thoại, KHÔNG đổi intent (để họ nói
# tiếp thì vẫn bám đúng chủ đề), nhưng cũng KHÔNG chạy lại analyst.
_ACKNOWLEDGEMENT = frozenset({
    "cảm ơn", "cám ơn", "cảm ơn bạn", "cám ơn bạn", "cảm ơn nhé", "cám ơn nhé",
    "cảm ơn nhiều", "cám ơn nhiều", "thanks", "thank you", "thank u", "tks", "ty",
    "hay quá", "tuyệt", "tuyệt vời", "ok cảm ơn", "ok cám ơn", "được rồi cảm ơn",
    "hiểu rồi", "rõ rồi", "biết rồi",
})

_DAU_CAU = " \t.!?,;:…"


def _chuan_hoa_cau(text: str) -> str:
    """Đưa câu về dạng so khớp: chuẩn hóa unicode, thường hóa, bỏ dấu câu."""
    return sec.normalize(text or "").lower().strip(_DAU_CAU)


def la_follow_up(text: str) -> bool:
    """Câu này có phải kiểu "nói tiếp đi" không?

    Args:
        text: Tin nhắn thô của người dùng.

    Returns:
        True nếu là câu follow-up ngắn, không mang thông tin mới.

    Examples:
        >>> la_follow_up("Ok")
        True
        >>> la_follow_up("bạn giúp tôi đi")
        True
        >>> la_follow_up("ok giờ tôi muốn xem kế hoạch trả nợ")
        False
    """
    cau = _chuan_hoa_cau(text)
    # Câu dài mang thông tin mới, kể cả khi mở đầu bằng "ok".
    if not cau or len(cau) > 40:
        return False
    # Lời cảm ơn không phải lời xin thêm — xem la_acknowledgement().
    if cau in _ACKNOWLEDGEMENT:
        return False
    return cau in _FOLLOW_UP


def la_acknowledgement(text: str) -> bool:
    """Câu này là khép lại lịch sự chứ không phải xin thêm?

    Args:
        text: Tin nhắn thô của người dùng.

    Returns:
        True với "cảm ơn", "hay quá", "hiểu rồi"...

    Examples:
        >>> la_acknowledgement("Cảm ơn bạn")
        True
        >>> la_acknowledgement("tiếp đi")
        False
    """
    cau = _chuan_hoa_cau(text)
    if not cau or len(cau) > 40:
        return False
    return cau in _ACKNOWLEDGEMENT


# ─────────────────────────────────────────────────────────────────────────
# Vòng đời phiên
# ─────────────────────────────────────────────────────────────────────────
def het_han(session: dict, bay_gio: Optional[float] = None) -> bool:
    """Phiên đã im lặng quá lâu chưa?

    Args:
        session: Dict phiên, cần có khóa ``last_seen``.
        bay_gio: Mốc thời gian để so, mặc định ``time.time()``. Tham số này tồn
            tại để test tua nhanh đồng hồ mà không phải chờ 30 phút thật.

    Returns:
        True nếu khoảng lặng vượt ``SESSION_TIMEOUT_S``.
    """
    truoc = session.get("last_seen")
    if not truoc:
        return False
    return (bay_gio if bay_gio is not None else time.time()) - truoc > SESSION_TIMEOUT_S


def cham_moc(session: dict, bay_gio: Optional[float] = None) -> None:
    """Đánh dấu phiên vừa có hoạt động."""
    session["last_seen"] = bay_gio if bay_gio is not None else time.time()


# ─────────────────────────────────────────────────────────────────────────
# Lịch sử
# ─────────────────────────────────────────────────────────────────────────
def ghi_nho(session: dict, vai: str, noi_dung: str) -> None:
    """Thêm một lượt nói vào lịch sử, cắt bớt phần cũ nhất nếu vượt trần.

    Args:
        session: Dict phiên.
        vai: ``"user"`` hoặc ``"assistant"``.
        noi_dung: Nội dung tin nhắn.

    Lưu ý:
        Cắt từ ĐẦU danh sách. Tin cũ nhất bị bỏ trước, vì ngữ cảnh gần luôn quan
        trọng hơn ngữ cảnh xa — và vì mỗi tin giữ lại là token phải trả tiền ở
        MỌI lượt sau, không phải một lần.
    """
    if not noi_dung:
        return
    lich_su: list[dict[str, Any]] = session.setdefault("history", [])
    lich_su.append({"role": vai, "content": noi_dung})
    if len(lich_su) > HISTORY_MAX_MESSAGES:
        del lich_su[: len(lich_su) - HISTORY_MAX_MESSAGES]


def gan_day(session: dict, gioi_han: Optional[int] = None) -> list[dict[str, Any]]:
    """Lấy các lượt nói gần nhất.

    Args:
        session: Dict phiên.
        gioi_han: Số tin tối đa. Mặc định ``HISTORY_MAX_MESSAGES``.

    Returns:
        Danh sách ``{"role", "content"}``, cũ trước mới sau.
    """
    lich_su = session.get("history") or []
    n = gioi_han or HISTORY_MAX_MESSAGES
    return lich_su[-n:]


def render(session: dict, nonce: str) -> str:
    """Dựng khối lịch sử để nhồi vào prompt của router.

    Args:
        session: Dict phiên.
        nonce: Chuỗi ngẫu nhiên của lượt này, dùng làm hàng rào.

    Returns:
        Khối text đã bọc hàng rào, hoặc chuỗi rỗng nếu chưa có lịch sử.

    Lưu ý:
        Mỗi dòng đi qua ``sanitize`` rồi mới ghép, và cả khối nằm trong hàng rào
        nonce. Lịch sử là chỗ payload sống dai nhất — gieo một lần, được đọc lại
        ở mọi lượt sau — nên nó phải được xử lý chặt hơn tin nhắn mới, không phải
        lỏng hơn.
    """
    lich_su = gan_day(session)
    if not lich_su:
        return ""

    dong = []
    for m in lich_su:
        noi_dung, _ = sec.clean(str(m.get("content", "")), limit=600)
        dong.append(f"{m.get('role', '?')}: {noi_dung}")

    khoi = "\n".join(dong)
    sec.scan_and_log(sec.normalize(khoi), source="conversation_history")
    return sec.wrap("conversation_history", khoi, nonce)


# ─────────────────────────────────────────────────────────────────────────
# Intent
# ─────────────────────────────────────────────────────────────────────────
def ghi_nho_intent(session: dict, action: str) -> None:
    """Cập nhật intent đang hoạt động, chỉ khi đó là intent phân tích."""
    if action in ANALYSIS_INTENTS:
        session["intent"] = action


def intent_hien_tai(session: dict) -> Optional[str]:
    """Intent phân tích gần nhất, hoặc None nếu chưa có."""
    intent = session.get("intent")
    return intent if intent in ANALYSIS_INTENTS else None
