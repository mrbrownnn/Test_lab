"""BLOCK 3 — Probe & drain.   25 points, 5 items (TODO 3.1 → 3.5).

No test touches the network or calls the model. Gradable with no quota left and
no wifi.
"""

from __future__ import annotations

import asyncio
import inspect
import signal
import time

import pytest

from conftest import rubric

from ai_finance_coach.api import health
from ai_finance_coach.runtime.lifecycle import ShutdownGuard


@pytest.fixture
def guard():
    """A clean guard per test — never touches the app's shared instance."""
    return ShutdownGuard()


@pytest.fixture
def keep_signals():
    """Restore the signal handlers after any test that called arm()."""
    saved = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    yield
    for sig, handler in saved.items():
        signal.signal(sig, handler)


# ═══════════════════════════════════════════════════════════════════════════
# TODO 3.1 — start_draining
# ═══════════════════════════════════════════════════════════════════════════
@rubric("3.1", 5, "start_draining bật cờ và gọi lại handler cũ")
def test_31_sets_draining_flag(guard):
    assert guard.draining is False
    guard.start_draining()
    assert guard.draining is True, "start_draining phải đặt self.draining = True"


@rubric("3.1", 5, "start_draining bật cờ và gọi lại handler cũ")
def test_31_calls_uvicorns_previous_handler(guard):
    """Forgetting to call the previous handler = the app raises the flag and then runs
    forever, so Railway has to hard-kill it."""
    called = []
    guard._previous[signal.SIGTERM] = lambda signum, frame: called.append(signum)

    guard.start_draining(signal.SIGTERM, None)

    assert called == [signal.SIGTERM], (
        "phải gọi lại handler cũ của uvicorn; không gọi thì process không bao giờ thoát"
    )


@rubric("3.1", 5, "start_draining bật cờ và gọi lại handler cũ")
def test_31_does_not_raise_without_previous_handler(guard):
    """Ctrl+C before arm() means _previous is empty — this must not raise."""
    guard.start_draining(signal.SIGINT, None)
    assert guard.draining is True


# ═══════════════════════════════════════════════════════════════════════════
# TODO 3.2 — arm
# ═══════════════════════════════════════════════════════════════════════════
@rubric("3.2", 5, "arm nhớ handler cũ TRƯỚC khi ghi đè")
def test_32_registers_for_both_sigterm_and_sigint(guard, keep_signals):
    guard.arm()
    for sig in (signal.SIGTERM, signal.SIGINT):
        assert signal.getsignal(sig) == guard.start_draining, (
            f"{sig!r} chưa được trỏ về start_draining"
        )


@rubric("3.2", 5, "arm nhớ handler cũ TRƯỚC khi ghi đè")
def test_32_remembers_previous_handler_not_itself(guard, keep_signals):
    """Swapping the two lines inside arm() makes _previous point at start_draining
    → step 3 of TODO 3.1 calls itself → infinite recursion. This test catches exactly
    that."""
    sentinel = lambda signum, frame: None  # noqa: E731
    signal.signal(signal.SIGTERM, sentinel)

    guard.arm()

    assert guard._previous[signal.SIGTERM] is sentinel, (
        "phải getsignal() TRƯỚC khi signal.signal(); đảo thứ tự là đệ quy vô tận"
    )
    assert guard._previous[signal.SIGTERM] is not guard.start_draining


# ═══════════════════════════════════════════════════════════════════════════
# TODO 3.3 — wait_for_drain
# ═══════════════════════════════════════════════════════════════════════════
@rubric("3.3", 5, "wait_for_drain dùng await, thoát sớm, có timeout")
async def test_33_returns_immediately_when_idle(guard):
    waited = await guard.wait_for_drain(5.0)
    assert waited < 1.0, f"in_flight=0 mà vẫn đợi {waited}s"


@rubric("3.3", 5, "wait_for_drain dùng await, thoát sớm, có timeout")
async def test_33_respects_the_timeout(guard):
    """A hung request must not keep the process alive forever."""
    guard.enter()
    started = time.monotonic()
    waited = await guard.wait_for_drain(0.6)
    real = time.monotonic() - started

    assert real < 2.0, "wait_for_drain không dừng ở timeout"
    assert waited >= 0.5, f"phải đợi gần hết timeout, thực tế {waited}s"


@rubric("3.3", 5, "wait_for_drain dùng await, thoát sớm, có timeout")
async def test_33_exits_as_soon_as_the_request_finishes(guard):
    """This is the test that catches `time.sleep`.

    time.sleep blocks the whole event loop → the task releasing the request below
    never runs → the function waits out the full timeout. With
    `await asyncio.sleep` it exits after ~0.3s.
    """
    guard.enter()

    async def finish_after_a_moment():
        await asyncio.sleep(0.3)
        guard.leave()

    task = asyncio.create_task(finish_after_a_moment())
    waited = await guard.wait_for_drain(5.0)
    await task

    assert waited < 2.0, (
        f"đợi {waited}s trong khi request xong sau 0.3s — "
        "dấu hiệu dùng time.sleep thay vì await asyncio.sleep"
    )


# ═══════════════════════════════════════════════════════════════════════════
# TODO 3.4 — /healthz
# ═══════════════════════════════════════════════════════════════════════════
@rubric("3.4", 5, "/healthz nhẹ, async, vẫn 200 khi đang drain")
def test_34_must_be_async(guard):
    """A plain `def` gets pushed onto FastAPI's 40-thread threadpool and queues behind
    40 chat turns of tens of seconds each → probe timeout → a healthy container gets
    restarted."""
    assert inspect.iscoroutinefunction(health.healthz), "/healthz phải là `async def`"


@rubric("3.4", 5, "/healthz nhẹ, async, vẫn 200 khi đang drain")
async def test_34_returns_all_three_fields():
    from ai_finance_coach.settings import SERVICE_NAME, SERVICE_VERSION

    body = await health.healthz()
    assert body["status"] == "ok"
    assert body["service"] == SERVICE_NAME
    assert body["version"] == SERVICE_VERSION


@rubric("3.4", 5, "/healthz nhẹ, async, vẫn 200 khi đang drain")
async def test_34_still_ok_without_api_key(monkeypatch):
    """Liveness must not depend on external configuration. Failing = "restart me"."""
    monkeypatch.setattr("ai_finance_coach.api.health.api_key_configured", lambda: False, raising=False)
    body = await health.healthz()
    assert body["status"] == "ok"


@rubric("3.4", 5, "/healthz nhẹ, async, vẫn 200 khi đang drain")
async def test_34_still_ok_while_draining():
    from ai_finance_coach.runtime.lifecycle import shutdown_guard

    shutdown_guard.draining = True
    try:
        body = await health.healthz()
        status = getattr(body, "status_code", 200)
        assert status == 200, "/healthz trả 503 lúc drain = bảo Railway restart, sai ý định"
        assert body["status"] == "ok"
    finally:
        shutdown_guard.draining = False


# ═══════════════════════════════════════════════════════════════════════════
# TODO 3.5 — /readyz
# ═══════════════════════════════════════════════════════════════════════════
def _status_of(result) -> int:
    return getattr(result, "status_code", 200)


def _body_of(result):
    import json

    raw = getattr(result, "body", None)
    return json.loads(raw) if raw is not None else result


@rubric("3.5", 5, "/readyz 503 khi drain / thiếu key / sai provider")
def test_35_must_be_async():
    assert inspect.iscoroutinefunction(health.readyz), "/readyz phải là `async def`"


@rubric("3.5", 5, "/readyz 503 khi drain / thiếu key / sai provider")
async def test_35_ready_returns_200(monkeypatch):
    monkeypatch.setattr("ai_finance_coach.api.health.provider_valid", lambda: True)
    monkeypatch.setattr("ai_finance_coach.api.health.api_key_configured", lambda: True)

    result = await health.readyz()
    assert _status_of(result) == 200
    body = _body_of(result)
    assert body["status"] == "ready"
    assert body["checks"] == {"provider": True, "api_key": True}


@rubric("3.5", 5, "/readyz 503 khi drain / thiếu key / sai provider")
async def test_35_missing_key_returns_503(monkeypatch):
    monkeypatch.setattr("ai_finance_coach.api.health.provider_valid", lambda: True)
    monkeypatch.setattr("ai_finance_coach.api.health.api_key_configured", lambda: False)

    result = await health.readyz()
    assert _status_of(result) == 503, "thiếu API key mà vẫn báo sẵn sàng nhận traffic"


@rubric("3.5", 5, "/readyz 503 khi drain / thiếu key / sai provider")
async def test_35_wrong_provider_returns_503(monkeypatch):
    """GOOGLE_API_KEY is set but MODEL_PROVIDER=openai — the most common
    misconfiguration, and only readiness catches it before the first user does."""
    monkeypatch.setattr("ai_finance_coach.api.health.provider_valid", lambda: False)
    monkeypatch.setattr("ai_finance_coach.api.health.api_key_configured", lambda: True)

    result = await health.readyz()
    assert _status_of(result) == 503


@rubric("3.5", 5, "/readyz 503 khi drain / thiếu key / sai provider")
async def test_35_draining_returns_503_immediately(monkeypatch):
    """Draining has to be checked BEFORE anything else: while shutting down, even a
    perfect configuration must not accept more traffic."""
    from ai_finance_coach.runtime.lifecycle import shutdown_guard

    monkeypatch.setattr("ai_finance_coach.api.health.provider_valid", lambda: True)
    monkeypatch.setattr("ai_finance_coach.api.health.api_key_configured", lambda: True)

    shutdown_guard.draining = True
    try:
        result = await health.readyz()
        assert _status_of(result) == 503, "đang drain mà /readyz vẫn 200 → Railway đẩy traffic vào"
    finally:
        shutdown_guard.draining = False


@rubric("3.5", 5, "/readyz 503 khi drain / thiếu key / sai provider")
async def test_35_must_not_call_the_model(monkeypatch):
    """The rule specific to an AI service: probes must not cost money.

    A 10s probe × 3 replicas = 25,920 calls/day just to ask 'are you ready'.
    """
    calls = []
    monkeypatch.setattr("ai_finance_coach.api.health.provider_valid", lambda: True)
    monkeypatch.setattr("ai_finance_coach.api.health.api_key_configured", lambda: True)
    monkeypatch.setattr("ai_finance_coach.llm.get_client", lambda: calls.append(1))

    await health.readyz()
    assert not calls, "/readyz gọi model — probe phải kiểm cái rẻ, không kiểm cái đắt"
