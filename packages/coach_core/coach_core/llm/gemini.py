"""Google Gemini client. Straight HTTP, no SDK.

    POST {base}/models/{model}:generateContent?key=...

Raw HTTP rather than the vendor SDK so that what goes over the wire is visible —
including ``usageMetadata``, which is what the cost ledger is built from. SDKs
are convenient and they hide exactly the fields an operator needs.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from coach_core import obs
from coach_core.settings import CoreSettings

from .base import LLMError, LLMResult
from .transport import LLMTransportError, build_client, post_with_retry


class GeminiClient:
    name = "gemini"

    def __init__(self, cfg: CoreSettings, http: httpx.AsyncClient | None = None) -> None:
        self._cfg = cfg
        self.model = cfg.model_name
        self._http = http or build_client(cfg)

    async def complete(self, *, system: str, user: str, json_mode: bool = False) -> LLMResult:
        url = f"{self._cfg.gemini_base_url}/models/{self.model}:generateContent"
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {},
        }
        if json_mode:
            # Native structured output, not a prompt instruction. The difference
            # in malformed-JSON rate between the two is large enough that
            # swapping providers is not the neutral operation it looks like —
            # see docs/adr/0005-provider-abstraction.md.
            payload["generationConfig"]["responseMimeType"] = "application/json"

        started = time.perf_counter()

        def record_failure(status: int | None, error: str, duration_ms: float) -> None:
            # Failed attempts are recorded too. A retry that eventually succeeds
            # still spent the user's latency budget, and a p99 that only counts
            # successes cannot explain itself.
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
                url,
                json=payload,
                params={"key": self._cfg.api_key},
                headers={"Content-Type": "application/json"},
                on_failure=record_failure,
            )
        except LLMTransportError as err:
            raise LLMError(
                f"Gemini call failed: {err}",
                status=err.status,
                retryable=err.retryable,
                attempts=err.attempts,
                body=err.body,
            ) from err

        data = response.json()
        candidate = (data.get("candidates") or [{}])[0]
        text = "".join(
            part.get("text", "") for part in (candidate.get("content", {}).get("parts") or [])
        )
        usage = data.get("usageMetadata") or {}
        result = LLMResult(
            text=text,
            prompt_tokens=usage.get("promptTokenCount") or 0,
            completion_tokens=usage.get("candidatesTokenCount") or 0,
            finish_reason=candidate.get("finishReason"),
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
