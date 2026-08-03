"""Tầng gọi model — KHÔNG SỬA.

    base.py     hợp đồng chung: LLMResult, LLMClient, LLMError
    gemini.py   HTTP client cho Google Gemini
    openai.py   HTTP client cho OpenAI

Không có SDK của nhà cung cấp, không có framework agent. Chỉ `httpx` và JSON —
đúng như một service AI chạy thật trên web.
"""

from __future__ import annotations

from typing import Optional

from ai_finance_coach.settings import MODEL_PROVIDER

from .base import LLMClient, LLMError, LLMResult

_client: Optional[LLMClient] = None


def get_client() -> LLMClient:
    """Một client dùng chung cho cả process.

    Dùng lại một ``httpx.AsyncClient`` là dùng lại connection pool: tránh bắt tay
    TLS lại từ đầu cho từng lệnh gọi. Với service gọi model vài lần mỗi request,
    đó là hàng trăm mili-giây mỗi lượt.
    """
    global _client
    if _client is None:
        if MODEL_PROVIDER == "openai":
            from .openai import OpenAIClient

            _client = OpenAIClient()
        elif MODEL_PROVIDER == "gemini":
            from .gemini import GeminiClient

            _client = GeminiClient()
        else:
            # Fail ngay lúc khởi động là cố ý: sai cấu hình phải lộ ra ở lần
            # deploy, không phải ở request đầu tiên của người dùng.
            raise ValueError(
                f"MODEL_PROVIDER={MODEL_PROVIDER!r} không hợp lệ. Chọn 'gemini' hoặc 'openai'."
            )
    return _client


async def close_client() -> None:
    """Đóng connection pool lúc tắt — gọi trong lifespan."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


__all__ = ["get_client", "close_client", "LLMClient", "LLMResult", "LLMError"]
