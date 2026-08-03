"""Endpoint nghiệp vụ — KHÔNG SỬA.

    GET  /              trang chat (HTML tĩnh, không cần Node/npm)
    POST /chat          chạy một lượt hội thoại, trả JSON
    GET  /session/{id}  state hiện tại, để panel bên phải vẽ card
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from ai_finance_coach import observability as obs
from ai_finance_coach.agent import run_turn
from ai_finance_coach.agent.profile import get_session
from ai_finance_coach.runtime.lifecycle import shutdown_guard

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

router = APIRouter()


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: Optional[str] = None


@router.get("/")
async def index():
    return FileResponse(WEB_DIR / "index.html")


@router.post("/chat")
async def chat(payload: ChatRequest):
    """Chạy agent một lượt.

    Không streaming ở Level 1 — cố ý. Đơn giản hơn, và quan trọng hơn là nó khiến
    bài graceful shutdown *có thật*: request này chạy vài chục giây, nên SIGTERM
    sẽ cắt trúng nó.
    """
    if shutdown_guard.draining:
        # Đang tắt dần thì từ chối việc MỚI. Nhận thêm lúc này là chắc chắn không
        # kịp làm xong, và người dùng chờ vô ích.
        return JSONResponse(
            status_code=503,
            content={"error": "service is shutting down, retry shortly"},
            headers={"Retry-After": "5"},
        )

    session_id = payload.session_id or obs.new_request_id()
    return await run_turn(session_id, payload.message)


@router.get("/session/{session_id}")
async def session_state(session_id: str):
    session = get_session(session_id)
    return {
        "profile": session["profile"],
        "budget": session.get("budget"),
        "savings": session.get("savings"),
        "debt": session.get("debt"),
    }
