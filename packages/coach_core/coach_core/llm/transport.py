"""Shared HTTP transport for every provider client.

One :class:`httpx.AsyncClient` per process, reused across calls: reusing the
connection pool means no fresh TLS handshake per call, which is hundreds of
milliseconds on a turn that makes up to five of them.

Two things live here rather than in the individual clients, because getting them
wrong is silent and expensive:

**Split timeouts.** A single ``timeout=60`` is one number doing three jobs. A
provider slow to *generate* is normal; a provider slow to *connect* is broken and
should fail fast so the retry lands on a healthy backend instead of queueing
behind a dead one.

**Retry classification.** 429 and 5xx are worth retrying; 400/401/403/404 are
not — a bad key does not become a good key on the second attempt, it just costs
another round trip and another log line. Retrying non-retryable errors is how a
provider outage turns into a self-inflicted outage.
"""

from __future__ import annotations

import asyncio
import random
import time
from typing import Callable, Optional

import httpx

from coach_core.settings import CoreSettings

# (status | None, error_label, duration_ms) -> None
FailureHook = Callable[[Optional[int], str, float], None]

# HTTP statuses where trying again can plausibly succeed.
RETRYABLE_STATUSES = frozenset({408, 409, 425, 429, 500, 502, 503, 504})

MAX_ATTEMPTS = 3
BASE_BACKOFF_S = 0.5
MAX_BACKOFF_S = 8.0


def build_client(cfg: CoreSettings) -> httpx.AsyncClient:
    """Create the process-wide HTTP client from domain settings."""
    return httpx.AsyncClient(
        timeout=httpx.Timeout(
            connect=cfg.llm_connect_timeout_s,
            read=cfg.llm_read_timeout_s,
            write=cfg.llm_connect_timeout_s,
            pool=cfg.llm_connect_timeout_s,
        ),
        limits=httpx.Limits(
            max_connections=cfg.llm_max_connections,
            max_keepalive_connections=cfg.llm_max_keepalive,
        ),
        follow_redirects=False,
    )


def is_retryable(status: Optional[int], exc: Optional[Exception] = None) -> bool:
    """Should this failure be retried?

    Args:
        status: HTTP status, or None when the request never got a response.
        exc: The transport exception, when there was one.

    Returns:
        True for transient failures. A transport error with no status (connection
        reset, DNS blip, read timeout) counts as transient; an explicit 4xx that
        is not in :data:`RETRYABLE_STATUSES` does not.
    """
    if status is not None:
        return status in RETRYABLE_STATUSES
    return isinstance(exc, httpx.HTTPError)


def backoff_delay(attempt: int, retry_after: Optional[float] = None) -> float:
    """Seconds to wait before ``attempt`` (1-indexed), with full jitter.

    Honours the provider's ``Retry-After`` when it sent one — it knows its own
    recovery window better than our exponent does. Full jitter rather than plain
    exponential because every worker retries on the same schedule otherwise, and
    a provider recovering from an incident gets a synchronised thundering herd
    exactly when it is least able to absorb one.
    """
    if retry_after is not None and retry_after >= 0:
        return min(retry_after, MAX_BACKOFF_S)
    ceiling = min(BASE_BACKOFF_S * (2 ** (attempt - 1)), MAX_BACKOFF_S)
    return random.uniform(0, ceiling)  # noqa: S311 — jitter, not cryptography


def parse_retry_after(response: httpx.Response) -> Optional[float]:
    """Read ``Retry-After`` as seconds, tolerating a malformed header."""
    raw = response.headers.get("Retry-After")
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


async def sleep_backoff(attempt: int, retry_after: Optional[float] = None) -> None:
    await asyncio.sleep(backoff_delay(attempt, retry_after))


async def post_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    json: dict,
    headers: Optional[dict] = None,
    params: Optional[dict] = None,
    on_failure: Optional[FailureHook] = None,
) -> tuple[httpx.Response, int]:
    """POST, retrying only what is worth retrying.

    Shared by every provider client so the retry policy is defined once. A
    per-client copy of this loop is how two providers end up with two different
    definitions of "transient", and how one of them quietly stops retrying at all.

    Args:
        client: The shared AsyncClient.
        url: Target URL.
        json: Request body.
        headers: Extra headers.
        params: Query parameters. Provider API keys go here for Gemini — note
            they are therefore in the URL, so this must never be logged.
        on_failure: Called once per failed attempt with
            ``(status, error_label, duration_ms)`` so the caller can record the
            failed attempt. Failures cost the user latency even when the retry
            succeeds, and a p99 with no failed-attempt lines in it is unreadable.

    Returns:
        ``(response, attempts)`` for any response with status < 400.

    Raises:
        LLMTransportError: Every attempt failed, or the failure was not retryable.
    """
    last_exc: Optional[Exception] = None
    last_status: Optional[int] = None
    last_body: str = ""

    for attempt in range(1, MAX_ATTEMPTS + 1):
        started = time.perf_counter()

        def elapsed() -> float:
            return round((time.perf_counter() - started) * 1000, 1)

        try:
            response = await client.post(url, json=json, headers=headers, params=params)
        except httpx.HTTPError as exc:
            last_exc, last_status = exc, None
            if on_failure:
                on_failure(None, type(exc).__name__, elapsed())
            if attempt == MAX_ATTEMPTS or not is_retryable(None, exc):
                break
            await sleep_backoff(attempt)
            continue

        if response.status_code < 400:
            return response, attempt

        last_status = response.status_code
        last_body = response.text[:500]
        last_exc = None
        if on_failure:
            on_failure(last_status, f"http_{last_status}", elapsed())

        if attempt == MAX_ATTEMPTS or not is_retryable(last_status):
            break
        await sleep_backoff(attempt, parse_retry_after(response))

    raise LLMTransportError(
        f"request to {_scrub(url)} failed",
        status=last_status,
        retryable=is_retryable(last_status, last_exc),
        attempts=MAX_ATTEMPTS if last_status is None or is_retryable(last_status) else 1,
        body=last_body,
        cause=last_exc,
    )


def _scrub(url: str) -> str:
    """Drop the query string — provider keys ride in it for some APIs."""
    return url.split("?", 1)[0]


class LLMTransportError(RuntimeError):
    """Transport-level failure, translated to :class:`~coach_core.llm.base.LLMError`
    by the calling client so callers only ever see one exception type."""

    def __init__(
        self,
        message: str,
        *,
        status: Optional[int],
        retryable: bool,
        attempts: int,
        body: str = "",
        cause: Optional[Exception] = None,
    ):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.attempts = attempts
        self.body = body
        self.__cause__ = cause
