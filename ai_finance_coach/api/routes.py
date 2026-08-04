"""Business endpoints — DO NOT EDIT.

    GET  /              chat page (static HTML, no Node/npm needed)
    POST /chat          run one conversation turn, return JSON
    GET  /session/{id}  current state, so the right-hand panel can draw its cards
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
    """Run one agent turn.

    No streaming at Level 1 — deliberately. It is simpler, and more importantly
    it makes the graceful-shutdown exercise *real*: this request runs for tens of
    seconds, so SIGTERM lands right in the middle of it.
    """
    if shutdown_guard.draining:
        # While draining, refuse NEW work. Accepting more now certainly will not
        # finish in time, and the user waits for nothing.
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
