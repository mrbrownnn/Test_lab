"""OpenAI client — DO NOT EDIT. Straight HTTP, no SDK.

    POST {base}/chat/completions

Compared with `gemini.py`: same `LLMResult` contract, a completely different
JSON shape. That is exactly why the abstraction in `base.py` exists — and also
why it has to stay thin: these two files differ by ~30 lines, which is not worth
building a framework over.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from ai_finance_coach import observability as obs
from ai_finance_coach.settings import LLM_TIMEOUT_S, OPENAI_BASE_URL, api_key, model_name

from .base import LLMError, LLMResult


class OpenAIClient:
    name = "openai"

    def __init__(self) -> None:
        self.model = model_name()
        self._http = httpx.AsyncClient(timeout=LLM_TIMEOUT_S)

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

        def elapsed() -> float:
            return round((time.perf_counter() - started) * 1000, 1)

        try:
            r = await self._http.post(
                f"{OPENAI_BASE_URL}/chat/completions",
                json=payload,
                headers={
                    "Authorization": f"Bearer {api_key()}",
                    "Content-Type": "application/json",
                },
            )
        except httpx.HTTPError as err:
            obs.record_llm_call(
                provider=self.name, model=self.model, duration_ms=elapsed(),
                prompt_tokens=0, completion_tokens=0, finish_reason=None,
                error=type(err).__name__,
            )
            raise LLMError(f"OpenAI call failed: {err}") from err

        if r.status_code >= 400:
            obs.record_llm_call(
                provider=self.name, model=self.model, duration_ms=elapsed(),
                prompt_tokens=0, completion_tokens=0, finish_reason=None,
                error=f"http_{r.status_code}",
            )
            raise LLMError(
                f"OpenAI returned {r.status_code}", status=r.status_code, body=r.text[:500]
            )

        data = r.json()
        choice = (data.get("choices") or [{}])[0]
        text = (choice.get("message") or {}).get("content") or ""
        usage = data.get("usage") or {}
        prompt_tokens = usage.get("prompt_tokens") or 0
        completion_tokens = usage.get("completion_tokens") or 0
        finish_reason = choice.get("finish_reason")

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
