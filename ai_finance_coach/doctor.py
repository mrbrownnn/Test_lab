"""Tự kiểm tra hệ thống — KHÔNG SỬA.

    python -m ai_finance_coach.doctor              kiểm nhanh, KHÔNG gọi model, không tốn tiền
    python -m ai_finance_coach.doctor --chat       chạy thêm một lượt chat thật (tốn quota)
    python -m ai_finance_coach.doctor --url ...    trỏ sang server khác (vd. bản trên Railway)

Trả lời đúng một câu hỏi: **hệ thống của tôi đang chạy tới đâu rồi?**

Ba tầng, kiểm từ trong ra ngoài:

    MÔI TRƯỜNG   Python, .env, provider, key      → chưa cần server
    TODO         10 hàm bạn phải viết              → chưa cần server
    SERVER       các endpoint qua HTTP             → cần server đang chạy

Vì sao mặc định KHÔNG gọi model: đây cũng chính là luật của `/readyz` ở TODO 3.5
— kiểm cái rẻ, đừng kiểm cái đắt. Một công cụ chẩn đoán mà mỗi lần chạy lại tốn
tiền thì bạn sẽ ngại chạy nó, đúng lúc cần nó nhất.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import signal
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OK, NO, WARN = "[OK]", "[--]", "[!!]"


def line(mark: str, label: str, note: str = "") -> None:
    print(f"  {mark}  {label:<34}{note}")


def head(title: str) -> None:
    print(f"\n  {title}")


# ═══════════════════════════════════════════════════════════════════════════
# Tầng 1 — môi trường
# ═══════════════════════════════════════════════════════════════════════════
def check_env() -> bool:
    head("MÔI TRƯỜNG")
    ok = True

    version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info >= (3, 10):
        line(OK, "Python", version)
    else:
        line(NO, "Python", f"{version} — cần 3.10 trở lên")
        ok = False

    try:
        from ai_finance_coach.settings import MODEL_PROVIDER, api_key, api_key_configured, model_label
    except Exception as exc:  # noqa: BLE001
        line(NO, "import ai_finance_coach.settings", f"{type(exc).__name__}: {exc}")
        return False

    if MODEL_PROVIDER in ("gemini", "openai"):
        line(OK, "MODEL_PROVIDER", MODEL_PROVIDER)
    else:
        line(NO, "MODEL_PROVIDER", f"{MODEL_PROVIDER!r} — phải là 'gemini' hoặc 'openai'")
        ok = False

    # Chỉ in ĐỘ DÀI key, không bao giờ in giá trị. Log và màn hình đều bị chụp lại.
    key_name = "OPENAI_API_KEY" if MODEL_PROVIDER == "openai" else "GOOGLE_API_KEY"
    if api_key_configured():
        line(OK, key_name, f"có ({len(api_key())} ký tự)")
    else:
        line(NO, key_name, "trống — đặt trong .env, KHÔNG phải .env.example")
        ok = False

    line(OK, "model", model_label())

    from ai_finance_coach.observability.cost import PRICE_PER_1K_INPUT, PRICE_PER_1K_OUTPUT

    line(OK, "giá /1K token", f"vào {PRICE_PER_1K_INPUT}  ra {PRICE_PER_1K_OUTPUT}")
    return ok


# ═══════════════════════════════════════════════════════════════════════════
# Tầng 2 — 10 TODO
#
# Cách phát hiện: gọi thẳng hàm với tham số vô hại. Còn `NotImplementedError`
# nghĩa là chưa làm. Phải gọi hàm GỐC trong từng module con — `ai_finance_coach.observability`
# đã bọc chúng bằng lớp tolerant, gọi qua đó thì không bao giờ thấy ngoại lệ.
# ═══════════════════════════════════════════════════════════════════════════
def _done(fn, *args, **kwargs) -> bool:
    """True nếu hàm đã được cài đặt. Nuốt stdout để log thử nghiệm không lọt ra."""
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            result = fn(*args, **kwargs)
            if asyncio.iscoroutine(result):
                asyncio.run(_drain(result))
        return True
    except NotImplementedError:
        return False
    except Exception:  # noqa: BLE001
        # Đã viết rồi nhưng còn lỗi — vẫn tính là "đã làm"; tests/ mới là nơi
        # phán xét đúng/sai. Doctor chỉ trả lời "tới đâu rồi".
        return True


async def _drain(coro):
    return await coro


def check_todos() -> tuple[list[tuple[str, bool]], list[tuple[str, bool]]]:
    from ai_finance_coach.api import health
    from ai_finance_coach.observability import access, cost, events, redact
    from ai_finance_coach.runtime.lifecycle import ShutdownGuard

    guard = ShutdownGuard()
    saved = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        b3 = [
            ("3.1  start_draining", _done(guard.start_draining)),
            ("3.2  arm", _done(guard.arm)),
            ("3.3  wait_for_drain", _done(guard.wait_for_drain, 0.0)),
            ("3.4  /healthz", _done(health.healthz)),
            ("3.5  /readyz", _done(health.readyz)),
        ]
    finally:
        # arm() cài handler vào chính tiến trình doctor — trả lại như cũ.
        for sig, handler in saved.items():
            with contextlib.suppress(ValueError, TypeError):
                signal.signal(sig, handler)

    b4 = [
        ("4.1  shape_of", _done(redact.shape_of, {"monthly_income": 1})),
        ("4.2  estimate_cost", _done(cost.estimate_cost, {})),
        ("4.3  record_llm_call", _done(
            events.record_llm_call, provider="x", model="x", duration_ms=0.0,
            prompt_tokens=0, completion_tokens=0)),
        ("4.4  record_step", _done(
            events.record_step, step=0, name="x", duration_ms=0.0, status="ok")),
        ("4.5  log_access", _done(
            access.log_access, method="GET", path="/x", status=200, duration_ms=0.0)),
    ]

    for title, items in (("BLOCK 3 — probe & drain", b3), ("BLOCK 4 — observability", b4)):
        head(title)
        for name, done in items:
            line(OK if done else NO, name, "" if done else "chưa làm")

    return b3, b4


# ═══════════════════════════════════════════════════════════════════════════
# Tầng 3 — server qua HTTP
# ═══════════════════════════════════════════════════════════════════════════
def check_server(base: str, do_chat: bool) -> bool | None:
    import httpx

    head(f"SERVER  {base}")

    try:
        with httpx.Client(base_url=base, timeout=10.0) as c:
            c.get("/healthz")
    except httpx.HTTPError:
        line(WARN, "không kết nối được", "server chưa chạy?")
        print()
        print("      uvicorn ai_finance_coach.main:app --reload")
        return None

    reachable = True
    with httpx.Client(base_url=base, timeout=10.0) as c:
        for path, why in (("/", "trang chat"), ("/healthz", "TODO 3.4"), ("/readyz", "TODO 3.5")):
            r = c.get(path)
            good = r.status_code == 200
            note = f"{r.status_code}   {why if not good else ''}".rstrip()
            line(OK if good else NO, f"GET  {path}", note)
            reachable &= good

        if do_chat:
            import time

            started = time.perf_counter()
            r = c.post("/chat", json={"message": "thu nhập 8000, tiền nhà 2400"}, timeout=120.0)
            took = time.perf_counter() - started
            if r.status_code == 200:
                body = r.json()
                steps = " → ".join(f"{s['name']}:{s['status']}" for s in body.get("steps", []))
                line(OK, "POST /chat", f"200   {steps}  ({took:.1f}s)")
                line(OK, "X-Request-Id", r.headers.get("X-Request-Id", "(thiếu)"))
            else:
                line(NO, "POST /chat", f"{r.status_code}   {r.text[:80]}")
                reachable = False
        else:
            line(WARN, "POST /chat", "bỏ qua — thêm --chat để gọi model thật")

    return reachable


# ═══════════════════════════════════════════════════════════════════════════
def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m ai_finance_coach.doctor", description=__doc__)
    ap.add_argument("--url", default=None, help="mặc định http://127.0.0.1:$PORT")
    ap.add_argument("--chat", action="store_true", help="gọi model thật một lượt (tốn quota)")
    args = ap.parse_args()

    print("\n  ─── AI Financial Coach · tự kiểm tra ───")

    env_ok = check_env()
    block3, block4 = check_todos()

    from ai_finance_coach.settings import PORT

    served = check_server(args.url or f"http://127.0.0.1:{PORT}", args.chat)

    n3 = sum(d for _, d in block3)
    n4 = sum(d for _, d in block4)

    head("TIẾN ĐỘ")
    line(OK if n3 == 5 else NO, "Block 3 — probe & drain", f"{n3}/5")
    line(OK if n4 == 5 else NO, "Block 4 — observability", f"{n4}/5")

    # TODO tiếp theo = cái ĐẦU TIÊN chưa làm, không phải cái thứ (đã làm + 1).
    # Học viên hay nhảy cóc, và một gợi ý sai còn tệ hơn không gợi ý.
    remaining = [name for name, done in block3 + block4 if not done]

    print()
    if not env_ok:
        print("  => Sửa phần MÔI TRƯỜNG trước — những phần sau phụ thuộc vào nó.")
    elif served is None:
        print("  => Code nạp được, server chưa chạy. Bật server rồi chạy lại.")
    elif not remaining and served:
        print("  => HỆ THỐNG CHẠY ĐẦY ĐỦ. Sang Block 5: deploy lên Railway.")
    else:
        nxt = remaining[0].split()[0] if remaining else "—"
        print(f"  => HỆ THỐNG ĐÃ CHẠY ĐƯỢC. Việc tiếp theo: TODO {nxt}.")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
