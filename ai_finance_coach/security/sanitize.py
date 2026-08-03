"""Làm sạch input trước khi đưa vào prompt — KHÔNG SỬA.

Tầng này KHÔNG quyết định chặn hay cho qua. Việc của nó là đưa văn bản về **dạng
chuẩn duy nhất**, để tầng phát hiện (`detect.py`) không phải đoán xem
``1gn0r3``, ``і gnore`` (chữ і Cyrillic) và ``ignore`` có phải cùng một thứ không.

Chuẩn hóa trước, phát hiện sau. Làm ngược lại là viết vô hạn regex cho vô hạn
cách viết cùng một câu.
"""

from __future__ import annotations

import re
import unicodedata

# ─────────────────────────────────────────────────────────────────────────
# Ký tự vô hình
#
# Zero-width và bidi override không hiển thị trên màn hình nhưng model VẪN đọc.
# Đó là cách giấu chỉ thị ngay giữa một câu trông hoàn toàn bình thường.
# ─────────────────────────────────────────────────────────────────────────
_INVISIBLE = re.compile(
    "["
    "​-‏"  # zero-width space/joiner + LTR/RTL mark
    "‪-‮"  # bidi embedding/override — đảo ngược thứ tự hiển thị
    "⁠-⁤"  # word joiner, invisible operators
    "᠎﻿"   # mongolian vowel separator, BOM
    "­"         # soft hyphen
    "]"
)

# ─────────────────────────────────────────────────────────────────────────
# Homoglyph
#
# NFKC KHÔNG gộp chữ Cyrillic "а" (U+0430) với chữ Latin "a" — chúng là hai ký
# tự khác nhau về mặt ngữ nghĩa Unicode. Nhưng trên màn hình chúng giống hệt
# nhau, nên "ignore" viết bằng о Cyrillic vượt qua mọi regex ASCII.
# Bảng dưới chỉ gồm những cặp thực sự hay bị lợi dụng, không phải toàn bộ.
# ─────────────────────────────────────────────────────────────────────────
_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x",
    "і": "i", "ѕ": "s", "ԁ": "d", "ɡ": "g", "ӏ": "l",
    "А": "A", "Е": "E", "О": "O", "Р": "P", "С": "C", "У": "Y", "Х": "X",
    "Ι": "I", "Ο": "O", "Ρ": "P", "Τ": "T", "Α": "A", "Β": "B", "Ε": "E",
})

_NHIEU_KHOANG_TRANG = re.compile(r"[ \t ]{3,}")
_NHIEU_DONG_TRONG = re.compile(r"\n{4,}")


def normalize(text: str) -> str:
    """Đưa văn bản về dạng chuẩn để so khớp. KHÔNG dùng để hiển thị lại cho người dùng.

    NFKC gộp full-width (``ｉｇｎｏｒｅ``) và nhiều biến thể trình bày về ASCII.
    Sau đó gỡ ký tự vô hình và quy đổi homoglyph.
    """
    if not text:
        return ""
    out = unicodedata.normalize("NFKC", text)
    out = _INVISIBLE.sub("", out)
    out = out.translate(_HOMOGLYPHS)
    out = _NHIEU_KHOANG_TRANG.sub("  ", out)
    out = _NHIEU_DONG_TRONG.sub("\n\n", out)
    return out.strip()


def truncate(text: str, limit: int) -> tuple[str, bool]:
    """Cắt bớt input quá dài. Trả về (văn bản, có bị cắt không).

    Chống context overflow: viết thật dài để đẩy system prompt ra xa khỏi chỉ thị
    cuối cùng model đọc được. Giới hạn cứng ở tầng ứng dụng rẻ hơn nhiều so với
    trả tiền token cho một cuộc tấn công.
    """
    if len(text) <= limit:
        return text, False
    return text[:limit], True


# Chuỗi trông giống thẻ đóng/mở của envelope. Người dùng thật không bao giờ gõ
# `</user_message>`; kẻ tấn công thì có, để thoát ra khỏi vùng dữ liệu.
#
# DANH SÁCH NÀY PHẢI PHỦ MỌI TÊN THẺ DÙNG TRONG ENVELOPE.
# Thêm một khối ngữ cảnh mới (vd. `conversation_history`) mà quên thêm tên nó
# vào đây là mở lại đúng lỗ hổng mà cả module này sinh ra để chặn — thẻ đóng giả
# sẽ đi thẳng vào prompt. Xem `tests/test_conversation.py`.
_THE_GIA = re.compile(
    r"</?\s*(user_message|financial_profile|prior_analysis[_a-z]*|conversation_history"
    r"|active_intent|untrusted[_a-z]*|system|instructions?)\b[^>]*>",
    re.I,
)


def neutralize_tags(text: str) -> str:
    """Vô hiệu hóa thẻ giả bằng cách thay ``<`` ``>`` thành ký tự nhìn giống nhưng khác mã.

    Không xóa hẳn: xóa đi là mất bằng chứng, và ta muốn model VẪN thấy có gì đó
    bất thường ở đây để nó không diễn giải phần sau như chỉ thị.
    """
    return _THE_GIA.sub(lambda m: "❰" + m.group(0)[1:-1] + "❱", text)


def clean(text: str, limit: int = 4000) -> tuple[str, bool]:
    """Chuỗi xử lý đầy đủ: chuẩn hóa → cắt → vô hiệu hóa thẻ giả."""
    normalized = normalize(text)
    cut, da_cat = truncate(normalized, limit)
    return neutralize_tags(cut), da_cat


def string_values(obj) -> list[str]:
    """Rút ra mọi giá trị CHUỖI trong một cấu trúc lồng nhau.

    Dùng khi cần quét một object đã cấu trúc hóa (như `profile`) thay vì quét bản
    JSON của nó.

    VÌ SAO KHÔNG QUÉT THẲNG CHUỖI JSON

    `json.dumps(profile)` chứa TÊN TRƯỜNG của chính ta — `"monthly_income":`,
    `"debts":`. Mẫu bắt "JSON giả do người dùng bịa" sẽ khớp với chúng, và MỌI
    request đều sinh một cảnh báo. Cảnh báo lúc nào cũng kêu thì bằng không có
    cảnh báo, và người trực ca sẽ tắt nó trong tuần đầu tiên.

    Chỉ GIÁ TRỊ CHUỖI mới do người dùng kiểm soát. Số không phải vector tấn công,
    tên trường là của ta.
    """
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for value in obj.values():
            out.extend(string_values(value))
    elif isinstance(obj, (list, tuple)):
        for value in obj:
            out.extend(string_values(value))
    return out
