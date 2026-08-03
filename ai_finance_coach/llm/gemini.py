"""Client Gemini — KHÔNG SỬA. Gọi thẳng HTTP, không qua SDK.

    POST {base}/models/{model}:generateContent?key=...

Vì sao gọi HTTP thuần thay vì dùng SDK của nhà cung cấp: bạn nhìn thấy chính xác
thứ đi qua dây — kể cả `usageMetadata`, thứ Block 4 quy ra tiền. SDK tiện, nhưng
nó giấu đúng những chi tiết mà một người vận hành cần thấy.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from ai_finance_coach import observability as obs
from ai_finance_coach.settings import GEMINI_BASE_URL, LLM_TIMEOUT_S, api_key, model_name

from .base import LLMError, LLMResult


class GeminiClient:
    name = "gemini"

    def __init__(self) -> None:
        self.model = model_name()
        self._http = httpx.AsyncClient(timeout=LLM_TIMEOUT_S)

    async def complete(self, *, system: str, user: str, json_mode: bool = False) -> LLMResult:
        url = f"{GEMINI_BASE_URL}/models/{self.model}:generateContent"
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {},
        }
        if json_mode:
            payload["generationConfig"]["responseMimeType"] = "application/json"

        started = time.perf_counter()

        def elapsed() -> float:
            return round((time.perf_counter() - started) * 1000, 1)

        try:
            r = await self._http.post(
                url,
                params={"key": api_key()},
                json=payload,
                headers={"Content-Type": "application/json"},
            )
        except httpx.HTTPError as err:
            # Ghi log CẢ KHI HỎNG. Lệnh gọi thất bại vẫn tốn thời gian của người
            # dùng, và chuỗi lỗi là thứ duy nhất giải thích được p99 xấu.
            obs.record_llm_call(
                provider=self.name, model=self.model, duration_ms=elapsed(),
                prompt_tokens=0, completion_tokens=0, finish_reason=None,
                error=type(err).__name__,
            )
            raise LLMError(f"gọi Gemini thất bại: {err}") from err

        if r.status_code >= 400:
            obs.record_llm_call(
                provider=self.name, model=self.model, duration_ms=elapsed(),
                prompt_tokens=0, completion_tokens=0, finish_reason=None,
                error=f"http_{r.status_code}",
            )
            raise LLMError(f"Gemini trả {r.status_code}", status=r.status_code, body=r.text[:500])

        data = r.json()
        candidate = (data.get("candidates") or [{}])[0]
        text = "".join(
            part.get("text", "") for part in (candidate.get("content", {}).get("parts") or [])
        )
        usage = data.get("usageMetadata") or {}
        prompt_tokens = usage.get("promptTokenCount") or 0
        completion_tokens = usage.get("candidatesTokenCount") or 0
        finish_reason = candidate.get("finishReason")

        obs.record_llm_call(
            provider=self.name, model=self.model, duration_ms=elapsed(),
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
            finish_reason=finish_reason,
        )
        return LLMResult(
            text=text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            finish_reason=finish_reason,
            raw=data,
        )

    async def aclose(self) -> None:
        await self._http.aclose()
