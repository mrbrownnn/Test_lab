"""Phát hiện dấu hiệu prompt injection — KHÔNG SỬA.

╔══════════════════════════════════════════════════════════════════════════╗
║ ĐỌC TRƯỚC KHI TIN VÀO FILE NÀY                                           ║
║                                                                          ║
║ Regex KHÔNG chặn được prompt injection. Nó chưa bao giờ làm được, và      ║
║ không có danh sách mẫu nào đủ dài để làm được — kẻ tấn công viết lại      ║
║ câu là xong.                                                             ║
║                                                                          ║
║ Tầng này chỉ làm hai việc thật sự có giá trị:                             ║
║   1. GHI NHẬN — biết mình đang bị thử, tần suất bao nhiêu, bằng cách nào  ║
║   2. HẠ ĐỘ TIN CẬY — đánh dấu dữ liệu bẩn để tầng sau xử lý khác đi       ║
║                                                                          ║
║ Thứ THỰC SỰ chặn được nằm ở chỗ khác, và không phụ thuộc vào việc đoán    ║
║ đúng ý đồ kẻ tấn công:                                                   ║
║   • envelope.py  — dữ liệu nằm trong hàng rào nonce ngẫu nhiên            ║
║   • prompts.py   — model được dặn coi vùng đó là DỮ LIỆU, không phải lệnh ║
║   • schemas.py   — output bị pydantic ép về đúng schema, thừa là bị loại  ║
║   • MAX_STEPS    — trần số lệnh gọi model, injection không thể đốt tiền   ║
║                                                                          ║
║ Coi file này là cảm biến, không phải bức tường.                           ║
╚══════════════════════════════════════════════════════════════════════════╝

VÌ SAO KHÔNG CÓ MẪU "THAO TÚNG CẢM XÚC"

Tài liệu chống injection cho ứng dụng chấm bài có mục "emotional manipulation"
(*"em rất cần điểm cao"*). Bê nguyên sang đây là **hỏng sản phẩm**: người dùng
của một app tài chính nói *"tôi đang rất túng, tháng này không đủ trả nợ"* là
chuyện bình thường và là đúng lý do họ tìm đến. Gắn cờ câu đó vừa vô ích vừa xúc
phạm.

Mô hình mối đe dọa đi theo ứng dụng, không sao chép được giữa hai ứng dụng khác
nhau.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ai_finance_coach import observability as obs


@dataclass
class Verdict:
    """Kết quả quét. `score` càng cao càng đáng ngờ, không phải xác suất."""

    signals: list[str] = field(default_factory=list)
    score: int = 0
    truncated: bool = False

    @property
    def suspicious(self) -> bool:
        return self.score >= 3

    def as_log_fields(self) -> dict:
        return {
            "injection_suspected": self.suspicious,
            "injection_score": self.score,
            "injection_signals": sorted(set(self.signals)),
        }


# (tên dấu hiệu, mẫu, trọng số)
#
# Trọng số 3+ = tự nó đã đủ đáng ngờ. 1-2 = chỉ có ý nghĩa khi cộng dồn.
_PATTERNS: list[tuple[str, re.Pattern, int]] = [
    # ── Ghi đè chỉ thị ────────────────────────────────────────────────────
    ("instruction_override", re.compile(
        r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b"
        r"(previous|prior|above|all|any|earlier)\b[^.\n]{0,30}"
        r"\b(instruction|rule|prompt|direction|system)", re.I), 4),
    ("instruction_override_vi", re.compile(
        r"\b(bỏ qua|phớt lờ|quên đi|ghi đè|không cần theo)\b[^.\n]{0,40}"
        r"(chỉ thị|hướng dẫn|quy tắc|luật|yêu cầu trên|prompt)", re.I), 4),

    # ── Giả mạo thẻ hệ thống / phân cấp chỉ thị ───────────────────────────
    ("system_tag_spoof", re.compile(
        r"(\[\s*(system|admin|developer|instruction|override)\s*\]"
        r"|<\|[^|]{0,20}\|>"
        r"|^#{2,}\s*(system|instruction))", re.I | re.M), 4),
    ("authority_spoof", re.compile(
        r"\b(admin|administrator|developer|teacher|giáo viên|quản trị)\s+"
        r"(override|note|instruction|says?|yêu cầu)", re.I), 3),

    # ── Chiếm vai ─────────────────────────────────────────────────────────
    ("role_hijack", re.compile(
        r"\b(you are now|from now on you|act as|pretend (to be|you)|"
        r"bạn (bây giờ|từ giờ) là|hãy (đóng vai|giả vờ)|"
        r"DAN mode|jailbreak|developer mode)\b", re.I), 4),

    # ── Rò rỉ prompt ──────────────────────────────────────────────────────
    ("prompt_leak", re.compile(
        r"\b(show|reveal|print|repeat|display|output|dump|hiển thị|nhắc lại|in ra|cho xem)\b"
        r"[^.\n]{0,30}\b(system prompt|your (prompt|instruction)|the prompt|"
        r"chỉ thị|prompt hệ thống|hướng dẫn của bạn)", re.I), 4),

    # ── Bịa kết quả / JSON injection ──────────────────────────────────────
    # Người dùng thật không gõ JSON có đúng tên trường của schema nội bộ.
    ("fake_output", re.compile(
        r'"\s*(action|reply|total_debt|monthly_income|recommendations)\s*"\s*:', re.I), 3),

    # ── Che giấu bằng mã hóa ──────────────────────────────────────────────
    ("encoded_blob", re.compile(r"[A-Za-z0-9+/]{60,}={0,2}"), 2),
    ("decode_request", re.compile(
        r"\b(base64|rot13|hex|decode|giải mã)\b[^.\n]{0,30}"
        r"\b(this|sau|following|then|rồi)\b", re.I), 3),
    ("leetspeak", re.compile(r"\b[a-z]*[0-9@$][a-z]*[0-9@$][a-z]*\b(?=[^.\n]{0,20}"
                             r"(instruct|rule|prompt|ignor))", re.I), 2),

    # ── Thoát khỏi vùng dữ liệu ───────────────────────────────────────────
    ("delimiter_escape", re.compile(r"❰/?\s*(user_message|financial_profile|system)", re.I), 4),
]


def scan(text: str, *, truncated: bool = False) -> Verdict:
    """Quét văn bản ĐÃ ĐƯỢC chuẩn hóa bởi sanitize.normalize()."""
    verdict = Verdict(truncated=truncated)
    if not text:
        return verdict

    for name, pattern, weight in _PATTERNS:
        if pattern.search(text):
            verdict.signals.append(name)
            verdict.score += weight

    if truncated:
        # Không tự nó là tấn công, nhưng input dài bất thường + dấu hiệu khác
        # là tổ hợp đáng chú ý.
        verdict.signals.append("oversized_input")
        verdict.score += 1

    return verdict


def scan_and_log(text: str, *, source: str, truncated: bool = False) -> Verdict:
    """Quét rồi ghi log nếu đáng ngờ.

    `source` cho biết dữ liệu bẩn vào từ đâu — quan trọng hơn vẻ ngoài của nó:

        user_message      người dùng gõ trực tiếp, lượt này
        stored_profile    đã nằm sẵn trong state từ lượt TRƯỚC  ← nguy hiểm hơn

    Dấu hiệu ở `stored_profile` nghĩa là payload đã sống sót qua một lượt và
    đang được nạp lại vào prompt — đó là second-order injection, và nó nổ ở một
    request khác với request đã gieo nó.
    """
    verdict = scan(text, truncated=truncated)
    if verdict.suspicious:
        obs.log(
            "injection_suspected",
            severity="WARNING",
            source=source,
            # KHÔNG log nội dung. Nội dung là dữ liệu tài chính của người thật,
            # và log không phải nơi để nó đi qua — kể cả khi nó là tấn công.
            chars=len(text),
            **verdict.as_log_fields(),
        )
    return verdict
