"""The turn API.

    POST /v1/sessions                        start a conversation
    POST /v1/sessions/{id}/turns             ask something  → 202 + turn id
    GET  /v1/turns/{id}                      poll one turn
    GET  /v1/turns/{id}/events               stream it (SSE)
    GET  /v1/sessions/{id}                   current cards

**Why a turn is accepted rather than answered.** One turn is up to five
sequential model calls over tens of seconds. Serving that inside the HTTP request
means: the request outlives ordinary proxy timeouts; a client that disconnects
has already been charged for work nobody will read; a rollout must drain for
longer than any health check will tolerate; and there is no way to retry without
the user retyping. Accepting the turn and streaming the result fixes all four,
and it is the reason the gateway can be a small, cheap, fast-draining process
while the worker is the slow one.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Any

from coach_core import obs
from coach_core.settings import settings as core_settings
from coach_platform import AuditRepository, SessionRepository, TurnJob, TurnRepository
from coach_platform.models import TurnStatus
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..deps import CurrentUser, DbSession, enforce_read_limits, enforce_turn_limits
from ..state import app_state

router = APIRouter(prefix="/v1", tags=["turns"])

# How often to emit an SSE comment when nothing is happening. Long turns are
# mostly silence, and proxies and mobile networks close an idle connection well
# before one finishes — from the client's side that is indistinguishable from
# the server having died.
HEARTBEAT_S = 15.0


class TurnRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class TurnAccepted(BaseModel):
    turn_id: uuid.UUID
    session_id: uuid.UUID
    status: TurnStatus
    events_url: str


class TurnView(BaseModel):
    turn_id: uuid.UUID
    status: TurnStatus
    reply: str | None = None
    steps: list[Any] = Field(default_factory=list)
    confidence: str | None = None
    failure_reason: str | None = None


@router.post("/sessions", status_code=status.HTTP_201_CREATED)
async def create_session(user: CurrentUser, db: DbSession) -> dict:
    session = await SessionRepository(db).create(user.id)
    return {"session_id": session.id}


@router.post(
    "/sessions/{session_id}/turns",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=TurnAccepted,
)
async def create_turn(
    session_id: uuid.UUID,
    payload: TurnRequest,
    user: CurrentUser,
    db: DbSession,
    response: Response,
    reserved_tokens: Annotated[float, Depends(enforce_turn_limits)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> TurnAccepted:
    """Accept a turn for processing.

    Returns 202 with a turn id. The answer arrives over
    ``GET /v1/turns/{id}/events``.

    ``Idempotency-Key`` is honoured and clients should send one. A turn costs
    real money and runs for tens of seconds with no streaming of its own, so a
    mobile client on a flaky connection will retry — and without a key the retry
    buys the same answer a second time while the user sees neither.
    """
    session = await SessionRepository(db).get_owned(session_id, user.id)
    if session is None:
        # 404, not 403. Confirming that a session id exists but belongs to
        # someone else is an enumeration oracle.
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="session not found")

    turns = TurnRepository(db)
    turn, created = await turns.claim_or_create(
        user_id=user.id,
        session_id=session.id,
        request_id=obs.request_id_var.get(),
        user_message=payload.message,
        idempotency_key=idempotency_key,
    )

    if created:
        await turns.append_event(
            turn.id, kind="accepted", payload={"status": TurnStatus.QUEUED.value}
        )
        # Publish AFTER the transaction commits, not here — see the note in
        # ``main.py`` on why this is deferred to a background task.
        _schedule_publish(
            request_job=TurnJob(
                turn_id=turn.id,
                user_id=user.id,
                session_id=session.id,
                request_id=obs.request_id_var.get(),
            ),
            reserved_tokens=reserved_tokens,
        )
    else:
        # A replay. Say so in a header rather than in the body, so a client that
        # ignores it still behaves correctly.
        response.headers["Idempotency-Replayed"] = "true"

    return TurnAccepted(
        turn_id=turn.id,
        session_id=session.id,
        status=turn.status,
        events_url=f"/v1/turns/{turn.id}/events",
    )


@router.get(
    "/turns/{turn_id}",
    response_model=TurnView,
    dependencies=[Depends(enforce_read_limits)],
)
async def get_turn(turn_id: uuid.UUID, user: CurrentUser, db: DbSession) -> TurnView:
    """Poll one turn. For clients that cannot hold an SSE connection."""
    turn = await TurnRepository(db).get_owned(turn_id, user.id)
    if turn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="turn not found")
    return TurnView(
        turn_id=turn.id,
        status=turn.status,
        reply=turn.reply,
        steps=turn.steps or [],
        confidence=turn.confidence,
        failure_reason=turn.failure_reason,
    )


@router.get("/turns/{turn_id}/events")
async def stream_turn(
    turn_id: uuid.UUID,
    request: Request,
    user: CurrentUser,
    db: DbSession,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    """Stream a turn's progress as Server-Sent Events.

    **Replay, then subscribe.** Events already recorded are read from Postgres
    starting after ``Last-Event-ID``, and only then does the stream attach to the
    live Redis channel. Subscribing first would lose everything that happened
    between the client's disconnect and its reconnect, because pub/sub does not
    remember — and on a turn that costs money, "permanently missed" is not an
    acceptable outcome for a three-second network blip.

    The browser sends ``Last-Event-ID`` automatically on reconnect, so resumption
    needs no client-side bookkeeping.
    """
    turns = TurnRepository(db)
    turn = await turns.get_owned(turn_id, user.id)
    if turn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="turn not found")

    after = _parse_last_event_id(last_event_id)
    replay = await turns.events_since(turn_id, after_sequence=after)
    already_finished = turn.status.terminal

    async def stream() -> AsyncIterator[str]:
        highest = after
        for event in replay:
            highest = event.sequence
            yield _sse(event.sequence, event.kind, event.payload)

        if already_finished:
            # Nothing more is coming. Closing here rather than waiting on a
            # channel that will never publish is what stops a client from
            # holding an open connection to a turn that ended yesterday.
            return

        events = app_state().events
        async for live in events.subscribe(turn_id, timeout_s=HEARTBEAT_S):
            if await request.is_disconnected():
                return
            if live is None:
                yield ": keepalive\n\n"
                continue
            if live.sequence <= highest:
                # Overlap between the replay and the live channel. De-duplicated
                # by sequence rather than by timing, because timing here is a
                # race we would lose intermittently.
                continue
            highest = live.sequence
            yield live.to_sse()
            if live.kind in ("succeeded", "failed", "deadline_exceeded", "cancelled"):
                return

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            # Tells nginx not to buffer. Without it the proxy holds each event
            # until its buffer fills and the "stream" arrives in one burst at
            # the end, which is a poll with extra steps.
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.get("/sessions/{session_id}", dependencies=[Depends(enforce_read_limits)])
async def get_session_state(session_id: uuid.UUID, user: CurrentUser, db: DbSession) -> dict:
    """The four data cards: profile, budget, savings, debt."""
    repo = SessionRepository(db)
    session = await repo.get_owned(session_id, user.id)
    if session is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="session not found")

    cfg = core_settings()
    state = await repo.load_state(
        session,
        history_limit=cfg.history_max_messages,
        idle_timeout_s=cfg.session_idle_timeout_s,
    )
    return {
        "session_id": session.id,
        "profile": state.get("profile") or {},
        "budget": state.get("budget"),
        "savings": state.get("savings"),
        "debt": state.get("debt"),
        "intent": state.get("intent"),
    }


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(session_id: uuid.UUID, user: CurrentUser, db: DbSession) -> Response:
    """Delete a conversation and everything derived from it.

    A financial profile the user cannot delete is a liability, not a feature —
    and under Nghị định 13/2023/NĐ-CP the right to erasure is not optional. The
    cascade removes messages, turns and events; the audit row records that a
    deletion happened without recording what was deleted.
    """
    repo = SessionRepository(db)
    session = await repo.get_owned(session_id, user.id)
    if session is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="session not found")

    await db.delete(session)
    await AuditRepository(db).record(
        action="session_deleted",
        user_id=user.id,
        request_id=obs.request_id_var.get(),
        detail={"session_id": str(session_id)},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _parse_last_event_id(raw: str | None) -> int:
    """Read ``Last-Event-ID``, treating anything malformed as "from the start".

    Client-supplied and therefore untrusted. A negative or non-numeric value must
    not raise — the failure mode of a bad header should be a slightly longer
    replay, not a 500 on every reconnect.
    """
    try:
        return max(0, int(raw or 0))
    except (TypeError, ValueError):
        return 0


def _sse(sequence: int, kind: str, payload: dict) -> str:
    import json

    return f"id: {sequence}\nevent: {kind}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _schedule_publish(*, request_job: TurnJob, reserved_tokens: float) -> None:
    """Publish the job once the request's transaction has committed.

    Publishing inside the transaction is a real race and not a theoretical one:
    the worker is a separate process that will read the turn row immediately, and
    if it wins the race the row is not there yet. It then acks a message for a
    turn that does not exist, and the turn is lost with the client still waiting.

    Deferred to the event loop so it runs after the dependency-managed
    transaction exits.
    """
    state = app_state()

    async def publish() -> None:
        try:
            await state.queue.publish(request_job)
        except Exception as exc:
            # The turn row exists and is QUEUED, so the stalled-turn sweep will
            # eventually fail it rather than leaving the client waiting forever.
            obs.log(
                "turn_publish_failed",
                severity="ERROR",
                turn_id=str(request_job.turn_id),
                error=obs.safe_error(exc),
            )

    # The reference is held deliberately. The event loop keeps only a WEAK
    # reference to a running task, so a task nobody else refers to can be
    # garbage-collected mid-await — here that means the turn is silently never
    # queued, and the user waits for an answer no worker was ever told to
    # produce. Discarding on completion keeps the set from growing.
    task = asyncio.get_running_loop().create_task(publish())
    _pending_publishes.add(task)
    task.add_done_callback(_pending_publishes.discard)


# Strong references to in-flight publish tasks. See _schedule_publish.
_pending_publishes: set[asyncio.Task] = set()
