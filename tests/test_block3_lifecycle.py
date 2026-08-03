"""BLOCK 3 — Probe & drain.   25 điểm, 5 mục (TODO 3.1 → 3.5).

Không test nào chạm mạng hay gọi model. Chấm được cả khi hết quota, cả khi mất wifi.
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
    """Guard sạch cho mỗi test — không đụng tới instance dùng chung của app."""
    return ShutdownGuard()


@pytest.fixture
def keep_signals():
    """Trả lại signal handler như cũ sau test có gọi arm()."""
    saved = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    yield
    for sig, handler in saved.items():
        signal.signal(sig, handler)


# ═══════════════════════════════════════════════════════════════════════════
# TODO 3.1 — start_draining
# ═══════════════════════════════════════════════════════════════════════════
@rubric("3.1", 5, "start_draining bật cờ và gọi lại handler cũ")
def test_31_bat_co_draining(guard):
    assert guard.draining is False
    guard.start_draining()
    assert guard.draining is True, "start_draining phải đặt self.draining = True"


@rubric("3.1", 5, "start_draining bật cờ và gọi lại handler cũ")
def test_31_goi_lai_handler_cua_uvicorn(guard):
    """Quên gọi lại handler cũ = app bật cờ rồi chạy mãi, Railway phải giết cứng."""
    called = []
    guard._previous[signal.SIGTERM] = lambda signum, frame: called.append(signum)

    guard.start_draining(signal.SIGTERM, None)

    assert called == [signal.SIGTERM], (
        "phải gọi lại handler cũ của uvicorn; không gọi thì process không bao giờ thoát"
    )


@rubric("3.1", 5, "start_draining bật cờ và gọi lại handler cũ")
def test_31_khong_no_khi_khong_co_handler_cu(guard):
    """Ctrl+C lúc chưa arm() thì _previous rỗng — không được ném ngoại lệ."""
    guard.start_draining(signal.SIGINT, None)
    assert guard.draining is True


# ═══════════════════════════════════════════════════════════════════════════
# TODO 3.2 — arm
# ═══════════════════════════════════════════════════════════════════════════
@rubric("3.2", 5, "arm nhớ handler cũ TRƯỚC khi ghi đè")
def test_32_dang_ky_cho_ca_sigterm_va_sigint(guard, keep_signals):
    guard.arm()
    for sig in (signal.SIGTERM, signal.SIGINT):
        assert signal.getsignal(sig) == guard.start_draining, (
            f"{sig!r} chưa được trỏ về start_draining"
        )


@rubric("3.2", 5, "arm nhớ handler cũ TRƯỚC khi ghi đè")
def test_32_nho_handler_cu_khong_phai_chinh_minh(guard, keep_signals):
    """Đảo thứ tự hai dòng trong arm() thì _previous chính là start_draining
    → TODO 3.1 gọi lại chính nó → đệ quy vô tận. Test này bắt đúng lỗi đó."""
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
async def test_33_khong_co_request_thi_ve_ngay(guard):
    waited = await guard.wait_for_drain(5.0)
    assert waited < 1.0, f"in_flight=0 mà vẫn đợi {waited}s"


@rubric("3.3", 5, "wait_for_drain dùng await, thoát sớm, có timeout")
async def test_33_ton_trong_timeout(guard):
    """Request treo không được giữ process sống mãi."""
    guard.enter()
    started = time.monotonic()
    waited = await guard.wait_for_drain(0.6)
    real = time.monotonic() - started

    assert real < 2.0, "wait_for_drain không dừng ở timeout"
    assert waited >= 0.5, f"phải đợi gần hết timeout, thực tế {waited}s"


@rubric("3.3", 5, "wait_for_drain dùng await, thoát sớm, có timeout")
async def test_33_thoat_ngay_khi_request_xong(guard):
    """Đây là test bắt `time.sleep`.

    time.sleep chặn cả event loop → task giải phóng request bên dưới không bao
    giờ chạy → hàm đợi hết timeout. Dùng `await asyncio.sleep` thì thoát sau ~0.3s.
    """
    guard.enter()

    async def xong_sau_mot_lat():
        await asyncio.sleep(0.3)
        guard.leave()

    task = asyncio.create_task(xong_sau_mot_lat())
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
def test_34_phai_la_async(guard):
    """`def` thường bị FastAPI đẩy xuống threadpool 40 luồng, xếp hàng sau 40
    lượt chat vài chục giây → probe timeout → restart container khỏe mạnh."""
    assert inspect.iscoroutinefunction(health.healthz), "/healthz phải là `async def`"


@rubric("3.4", 5, "/healthz nhẹ, async, vẫn 200 khi đang drain")
async def test_34_tra_du_ba_truong():
    from ai_finance_coach.settings import SERVICE_NAME, SERVICE_VERSION

    body = await health.healthz()
    assert body["status"] == "ok"
    assert body["service"] == SERVICE_NAME
    assert body["version"] == SERVICE_VERSION


@rubric("3.4", 5, "/healthz nhẹ, async, vẫn 200 khi đang drain")
async def test_34_van_ok_khi_thieu_api_key(monkeypatch):
    """Liveness không được phụ thuộc cấu hình bên ngoài. Fail = 'restart tôi đi'."""
    monkeypatch.setattr("ai_finance_coach.api.health.api_key_configured", lambda: False, raising=False)
    body = await health.healthz()
    assert body["status"] == "ok"


@rubric("3.4", 5, "/healthz nhẹ, async, vẫn 200 khi đang drain")
async def test_34_van_ok_khi_dang_drain():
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
def test_35_phai_la_async():
    assert inspect.iscoroutinefunction(health.readyz), "/readyz phải là `async def`"


@rubric("3.5", 5, "/readyz 503 khi drain / thiếu key / sai provider")
async def test_35_san_sang_thi_200(monkeypatch):
    monkeypatch.setattr("ai_finance_coach.api.health.provider_valid", lambda: True)
    monkeypatch.setattr("ai_finance_coach.api.health.api_key_configured", lambda: True)

    result = await health.readyz()
    assert _status_of(result) == 200
    body = _body_of(result)
    assert body["status"] == "ready"
    assert body["checks"] == {"provider": True, "api_key": True}


@rubric("3.5", 5, "/readyz 503 khi drain / thiếu key / sai provider")
async def test_35_thieu_key_thi_503(monkeypatch):
    monkeypatch.setattr("ai_finance_coach.api.health.provider_valid", lambda: True)
    monkeypatch.setattr("ai_finance_coach.api.health.api_key_configured", lambda: False)

    result = await health.readyz()
    assert _status_of(result) == 503, "thiếu API key mà vẫn báo sẵn sàng nhận traffic"


@rubric("3.5", 5, "/readyz 503 khi drain / thiếu key / sai provider")
async def test_35_sai_provider_thi_503(monkeypatch):
    """GOOGLE_API_KEY đã đặt nhưng MODEL_PROVIDER=openai — lỗi cấu hình hay gặp
    nhất, và chỉ readiness mới bắt được trước khi người dùng đầu tiên gặp lỗi."""
    monkeypatch.setattr("ai_finance_coach.api.health.provider_valid", lambda: False)
    monkeypatch.setattr("ai_finance_coach.api.health.api_key_configured", lambda: True)

    result = await health.readyz()
    assert _status_of(result) == 503


@rubric("3.5", 5, "/readyz 503 khi drain / thiếu key / sai provider")
async def test_35_drain_thi_503_ngay(monkeypatch):
    """Drain phải được kiểm TRƯỚC mọi thứ khác: đang tắt thì dù cấu hình hoàn
    hảo cũng không được nhận thêm traffic."""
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
async def test_35_khong_duoc_goi_model(monkeypatch):
    """Luật riêng của service AI: probe không được tốn tiền.

    Probe 10s × 3 replica = 25.920 lệnh gọi/ngày chỉ để hỏi 'sẵn sàng chưa'.
    """
    goi = []
    monkeypatch.setattr("ai_finance_coach.api.health.provider_valid", lambda: True)
    monkeypatch.setattr("ai_finance_coach.api.health.api_key_configured", lambda: True)
    monkeypatch.setattr("ai_finance_coach.llm.get_client", lambda: goi.append(1))

    await health.readyz()
    assert not goi, "/readyz gọi model — probe phải kiểm cái rẻ, không kiểm cái đắt"
