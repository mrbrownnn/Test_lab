"""Điểm khởi động của service — KHÔNG SỬA.

    uvicorn ai_finance_coach.main:app --reload      # dev
    python -m ai_finance_coach.main                 # chạy thẳng

Mở http://localhost:8000 để chat với coach.
Probe: /healthz và /readyz

File này chỉ làm đúng ba việc: ráp router, gắn middleware, khai báo lifespan.
Không có logic nghiệp vụ nào ở đây — đó là dấu hiệu của một entrypoint sạch.
"""

from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from ai_finance_coach import observability as obs
from ai_finance_coach.api import health, routes
from ai_finance_coach.llm import close_client
from ai_finance_coach.runtime.lifecycle import shutdown_guard
from ai_finance_coach.settings import (
    DRAIN_DELAY_S,
    PORT,
    SERVICE_NAME,
    SERVICE_VERSION,
    api_key_configured,
    model_label,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """arm() chạy SAU khi uvicorn cài signal handler của nó — xem runtime/lifecycle.py.

    Hai `try` bên dưới để service vẫn khởi động được khi TODO 3.2 / 3.3 chưa làm —
    xem giải thích trong ai_finance_coach/observability/__init__.py. Chưa làm thì bạn mất
    graceful shutdown (và Block 5 sẽ rớt), nhưng vẫn chat thử được từ phút đầu.
    """
    try:
        shutdown_guard.arm()
    except NotImplementedError as exc:
        obs.todo_pending(exc)
    except ValueError as exc:
        # `signal.signal()` chỉ gọi được từ MAIN THREAD. Uvicorn thật luôn chạy
        # lifespan ở main thread nên không bao giờ vào đây — nhưng TestClient và
        # notebook thì không, và ta không muốn cả bộ test đổ vì lý do môi trường.
        # Ghi lại thay vì nuốt im: nếu dòng này xuất hiện trong log PRODUCTION
        # thì graceful shutdown đang không hoạt động.
        obs.log("signal_arm_skipped", severity="WARNING", reason=str(exc))

    obs.log(
        "service_started",
        service=SERVICE_NAME,
        version=SERVICE_VERSION,
        model=model_label(),
        drain_delay_s=DRAIN_DELAY_S,
    )
    yield

    try:
        waited = await shutdown_guard.wait_for_drain(DRAIN_DELAY_S)
    except NotImplementedError as exc:
        obs.todo_pending(exc)
        waited = 0.0

    await close_client()
    obs.log("service_stopped", service=SERVICE_NAME, drained_s=waited)


app = FastAPI(title="AI Financial Coach", version=SERVICE_VERSION, lifespan=lifespan)


@app.middleware("http")
async def request_context(request: Request, call_next):
    """Gắn request_id, đếm request đang chạy, ghi một dòng access log.

    Nhận ``X-Request-Id`` từ client/proxy nếu có (để nối log giữa các tầng), không
    có thì sinh mới. Trả lại trong response header — ở Block 5, khi một request
    lỗi giữa lúc redeploy, đây là thứ duy nhất cho biết nó rơi vào container cũ
    hay container mới.
    """
    rid = request.headers.get("X-Request-Id") or obs.new_request_id()
    token = obs.request_id_var.set(rid)
    shutdown_guard.enter()
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-Id"] = rid
        return response
    finally:
        shutdown_guard.leave()
        obs.log_access(
            method=request.method,
            path=request.url.path,
            status=status,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        obs.request_id_var.reset(token)


app.include_router(health.router)
app.include_router(routes.router)


if __name__ == "__main__":
    import uvicorn

    if not api_key_configured():
        print("⚠️  Thiếu API key cho MODEL_PROVIDER đang chọn.")
        print("   PowerShell : $env:GOOGLE_API_KEY='...'")
        print("   bash/zsh   : export GOOGLE_API_KEY='...'")
        print("   Xem .env.example để biết cần key nào.")
        print()

    # Cloud tự gán PORT và KHÔNG cho chọn. Cố định 8000 là deploy fail ở Block 5.
    uvicorn.run(app, host="0.0.0.0", port=PORT)
