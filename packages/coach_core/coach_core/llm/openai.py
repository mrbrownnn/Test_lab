"""OpenAI client. Straight HTTP, no SDK.

    POST {base}/chat/completions

Same reasoning as the Gemini client: the ``usage`` block is what the cost ledger
is built from, and an SDK would hide it behind an object.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from coach_core import obs
from coach_core.settings import CoreSettings

from .base import LLMError, LLMResult
from .transport import LLMTransportError, build_client, post_with_retry


class OpenAIClient:
    name = "openai"

    def __init__(self, cfg: CoreSettings, http: httpx.AsyncClient | None = None) -> None:
        self._cfg = cfg
        self.model = cfg.model_name
        self._http = http or build_client(cfg)

    async def complete(self, *, system: str, user: str, json_mode: bool = False) -> LLMResult:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        started = time.perf_counter()

        def record_failure(status: int | None, error: str, duration_ms: float) -> None:
            obs.record_llm_call(
                provider=self.name,
                model=self.model,
                duration_ms=duration_ms,
                prompt_tokens=0,
                completion_tokens=0,
                finish_reason=None,
                error=error,
            )

        try:
            response, attempts = await post_with_retry(
                self._http,
                f"{self._cfg.openai_base_url}/chat/completions",
                json=payload,
                headers={
                    "Authorization": f"Bearer {self._cfg.api_key}",
                    "Content-Type": "application/json",
                },
                on_failure=record_failure,
            )
        except LLMTransportError as err:
            raise LLMError(
                f"OpenAI call failed: {err}",
                status=err.status,
                retryable=err.retryable,
                attempts=err.attempts,
                body=err.body,
            ) from err

        data = response.json()
        choice = (data.get("choices") or [{}])[0]
        usage = data.get("usage") or {}
        result = LLMResult(
            text=(choice.get("message") or {}).get("content") or "",
            prompt_tokens=usage.get("prompt_tokens") or 0,
            completion_tokens=usage.get("completion_tokens") or 0,
            finish_reason=choice.get("finish_reason"),
            attempts=attempts,
            raw=data,
        )

        obs.record_llm_call(
            provider=self.name,
            model=self.model,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            finish_reason=result.finish_reason,
            attempts=attempts,
        )
        return result

    async def aclose(self) -> None:
        await self._http.aclose()
