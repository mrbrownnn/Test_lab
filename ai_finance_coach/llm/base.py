"""Hợp đồng chung cho mọi nhà cung cấp model — KHÔNG SỬA.

Cả service chỉ biết đúng interface này. Gemini hay OpenAI là chi tiết nằm sau nó.

Đây là lớp trừu tượng **mỏng nhất có thể**: một hàm, một kiểu dữ liệu trả về.
Đủ để đổi nhà cung cấp bằng biến môi trường, và không đủ dày để che mất thứ
quan trọng nhất — số token và độ trễ của từng lệnh gọi.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Protocol


@dataclass
class LLMResult:
    """Kết quả một lệnh gọi model.

    ``prompt_tokens`` / ``completion_tokens`` là thứ Block 4 quy ra tiền. Nhà
    cung cấp nào cũng trả về chúng, chỉ khác tên trường — việc của từng client là
    dịch về đúng hai cái tên này.

    Attributes:
        text: Nội dung model sinh ra. Chuỗi rỗng nếu model không trả gì.
        prompt_tokens: Số token đầu vào. 0 khi nhà cung cấp không báo.
        completion_tokens: Số token đầu ra. 0 khi nhà cung cấp không báo.
        finish_reason: Lý do dừng sinh. ``"length"`` nghĩa là bị cắt vì chạm
            giới hạn token — HTTP vẫn 200 nhưng câu trả lời cụt.
        raw: Nguyên văn JSON của nhà cung cấp, để debug khi parse hỏng.
    """

    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    finish_reason: Optional[str] = None
    raw: dict = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        """Tổng token của lệnh gọi, dùng để cộng dồn chi phí ở Block 4."""
        return self.prompt_tokens + self.completion_tokens


class LLMClient(Protocol):
    """Hợp đồng mà mọi client nhà cung cấp phải thỏa mãn.

    Attributes:
        name: Tên nhà cung cấp, đi vào log ở trường ``provider``.
        model: ID model cụ thể đang dùng.
    """

    name: str
    model: str

    async def complete(
        self, *, system: str, user: str, json_mode: bool = False
    ) -> LLMResult:
        """Gọi model một lần.

        Args:
            system: Chỉ dẫn hệ thống (vai trò, ràng buộc, schema mong đợi).
            user: Nội dung của người dùng cho lượt này.
            json_mode: Bắt model trả về JSON hợp lệ thay vì văn xuôi.

        Returns:
            LLMResult đã chuẩn hóa, kể cả khi model trả về nội dung rỗng.

        Raises:
            LLMError: Khi lệnh gọi thất bại vì mạng hoặc HTTP >= 400.
        """
        ...

    async def aclose(self) -> None:
        """Đóng connection pool. ``lifespan`` gọi lúc service tắt."""
        ...


class LLMError(RuntimeError):
    """Gọi model thất bại. Mang theo status để tầng trên phân loại được.

    Phân biệt 429/5xx (đáng retry) với 4xx khác (sai key, sai model — retry vô
    ích) là nền của Level 2. Ở Level 1 ta chỉ cần log đúng.
    """

    def __init__(self, message: str, *, status: Optional[int] = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body
