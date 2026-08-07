"""Repositories: the only place SQL is written.

The domain core works on a plain ``session`` dict — ``{"profile": ..., "history":
[...], "budget": {...}}``. That shape is the core's business and this module
translates it to and from rows, so persistence can change without the reasoning
layer noticing.

That translation is the whole point of the boundary. The core stays pure and
synchronously testable with no database at all, which is what makes 199 of its
tests run in under a second.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Sequence

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .models import (
    AuditLog,
    Message,
    Session,
    Turn,
    TurnEvent,
    TurnStatus,
    UsageLedger,
    User,
)


def _as_utc(value: datetime) -> datetime:
    """Treat a naive timestamp as UTC.

    Every timestamp in this schema is declared ``timezone=True`` and every write
    goes in as UTC, so a naive value coming back means the driver dropped the
    offset, not that the instant is unknown. Comparing without normalising raises
    ``TypeError`` — which surfaces as a 500 on an ordinary read, from a line that
    looks like arithmetic.
    """
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


class UserRepository:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def upsert_from_claims(
        self, *, issuer: str, subject: str, display_name: Optional[str] = None
    ) -> User:
        """Find or create the user behind a verified token.

        Upsert rather than select-then-insert: two concurrent first requests from
        the same new user would otherwise race and one would fail on the unique
        constraint, turning a successful login into a 500.
        """
        stmt = (
            pg_insert(User)
            .values(issuer=issuer, subject=subject, display_name=display_name)
            .on_conflict_do_update(
                index_elements=["issuer", "subject"],
                set_={"display_name": display_name},
            )
            .returning(User)
        )
        return (await self._db.execute(stmt)).scalar_one()

    async def get(self, user_id: uuid.UUID) -> Optional[User]:
        return await self._db.get(User, user_id)


class SessionRepository:
    """Reads and writes the conversation state the domain core operates on."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def create(self, user_id: uuid.UUID) -> Session:
        session = Session(user_id=user_id, profile={}, tool_results={})
        self._db.add(session)
        await self._db.flush()
        return session

    async def get_owned(
        self, session_id: uuid.UUID, user_id: uuid.UUID
    ) -> Optional[Session]:
        """Fetch a session, scoped to its owner.

        Ownership is part of the QUERY, not a check afterwards. A repository
        method that can return another user's row is one forgotten ``if`` away
        from an authorisation bug, and this is a financial profile.
        """
        stmt = select(Session).where(
            Session.id == session_id, Session.user_id == user_id
        )
        return (await self._db.execute(stmt)).scalar_one_or_none()

    async def load_state(
        self, session: Session, *, history_limit: int, idle_timeout_s: float
    ) -> dict[str, Any]:
        """Build the dict shape ``coach_core`` expects.

        Args:
            session: The session row.
            history_limit: How many recent messages to carry.
            idle_timeout_s: Silence after which this counts as a new conversation.

        Returns:
            ``{"profile", "history", "intent", "budget", "savings", "debt"}``.

        Note:
            An expired session is returned EMPTY rather than deleted. The rows
            stay for support and audit; what resets is the working state. Deleting
            here would mean a user's history vanishing because they went to lunch.
        """
        age = datetime.now(timezone.utc) - _as_utc(session.last_seen_at)
        if age > timedelta(seconds=idle_timeout_s):
            return {"profile": session.profile or {}, "history": [], "intent": None}

        stmt = (
            select(Message)
            .where(Message.session_id == session.id)
            .order_by(Message.created_at.desc())
            .limit(history_limit)
        )
        rows = list((await self._db.execute(stmt)).scalars())
        rows.reverse()

        return {
            "profile": session.profile or {},
            "history": [{"role": m.role, "content": m.content} for m in rows],
            "intent": session.current_intent,
            **(session.tool_results or {}),
        }

    async def save_state(self, session: Session, state: dict[str, Any]) -> None:
        """Write the core's dict back, minus what belongs in other tables."""
        session.profile = state.get("profile") or {}
        session.current_intent = state.get("intent")
        session.tool_results = {
            key: state[key]
            for key in ("budget", "savings", "debt")
            if state.get(key)
        }
        session.last_seen_at = datetime.now(timezone.utc)

    async def append_messages(
        self, session_id: uuid.UUID, messages: Sequence[tuple[str, str]]
    ) -> None:
        """Append ``(role, content)`` pairs."""
        self._db.add_all(
            Message(session_id=session_id, role=role, content=content)
            for role, content in messages
        )

    async def purge_idle(self, older_than_s: float, *, limit: int = 1000) -> int:
        """Delete sessions untouched for ``older_than_s``. Returns rows removed.

        Retention, not caching. The in-memory version had no eviction at all,
        which is a slow OOM in a process whose entire shutdown story assumes it
        gets to exit on its own terms.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=older_than_s)
        doomed = (
            select(Session.id)
            .where(Session.last_seen_at < cutoff)
            .limit(limit)
            .scalar_subquery()
        )
        result = await self._db.execute(
            delete(Session).where(Session.id.in_(doomed))
        )
        return result.rowcount or 0


class TurnRepository:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def claim_or_create(
        self,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        request_id: str,
        user_message: str,
        idempotency_key: Optional[str],
    ) -> tuple[Turn, bool]:
        """Create a turn, or return the existing one for this idempotency key.

        Returns:
            ``(turn, created)``. ``created=False`` means this is a retry of a
            request already in flight or already answered — the caller must NOT
            enqueue it again.

        Note:
            A turn is tens of seconds of work and several dollars-worth of model
            calls per thousand users. A mobile client on a flaky connection will
            retry; without this the retry buys the same answer twice and the user
            sees neither.
        """
        if idempotency_key:
            existing = await self._db.execute(
                select(Turn).where(
                    Turn.user_id == user_id,
                    Turn.idempotency_key == idempotency_key,
                )
            )
            found = existing.scalar_one_or_none()
            if found is not None:
                return found, False

        turn = Turn(
            user_id=user_id,
            session_id=session_id,
            request_id=request_id,
            user_message=user_message,
            idempotency_key=idempotency_key,
            status=TurnStatus.QUEUED,
        )
        self._db.add(turn)
        await self._db.flush()
        return turn, True

    async def get_owned(self, turn_id: uuid.UUID, user_id: uuid.UUID) -> Optional[Turn]:
        stmt = select(Turn).where(Turn.id == turn_id, Turn.user_id == user_id)
        return (await self._db.execute(stmt)).scalar_one_or_none()

    async def mark_running(self, turn_id: uuid.UUID) -> bool:
        """Move QUEUED → RUNNING, exactly once.

        Returns:
            True if this caller won the transition. False means another worker
            already has it — the queue delivers at least once, so two workers
            receiving the same turn is normal operation, not an incident. What
            must not happen is both of them paying for it.
        """
        result = await self._db.execute(
            update(Turn)
            .where(Turn.id == turn_id, Turn.status == TurnStatus.QUEUED)
            .values(
                status=TurnStatus.RUNNING,
                started_at=datetime.now(timezone.utc),
                attempts=Turn.attempts + 1,
            )
        )
        return (result.rowcount or 0) == 1

    async def finish(
        self,
        turn_id: uuid.UUID,
        *,
        status: TurnStatus,
        reply: Optional[str] = None,
        steps: Optional[list] = None,
        confidence: Optional[str] = None,
        failure_reason: Optional[str] = None,
    ) -> None:
        await self._db.execute(
            update(Turn)
            .where(Turn.id == turn_id)
            .values(
                status=status,
                reply=reply,
                steps=steps or [],
                confidence=confidence,
                failure_reason=failure_reason,
                finished_at=datetime.now(timezone.utc),
            )
        )

    async def append_event(
        self, turn_id: uuid.UUID, *, kind: str, payload: dict
    ) -> TurnEvent:
        """Append a progress event, numbering it server-side.

        The sequence comes from a COUNT inside the same transaction rather than
        from the caller: a worker that retries a step would otherwise reuse a
        number, and a reconnecting client resuming from ``Last-Event-ID`` would
        silently skip everything after it.
        """
        next_seq = await self._db.scalar(
            select(func.coalesce(func.max(TurnEvent.sequence), 0) + 1).where(
                TurnEvent.turn_id == turn_id
            )
        )
        event = TurnEvent(
            turn_id=turn_id, sequence=next_seq or 1, kind=kind, payload=payload
        )
        self._db.add(event)
        await self._db.flush()
        return event

    async def events_since(
        self, turn_id: uuid.UUID, after_sequence: int = 0
    ) -> list[TurnEvent]:
        """Events a reconnecting client missed."""
        stmt = (
            select(TurnEvent)
            .where(TurnEvent.turn_id == turn_id, TurnEvent.sequence > after_sequence)
            .order_by(TurnEvent.sequence)
        )
        return list((await self._db.execute(stmt)).scalars())

    async def reclaim_stalled(self, running_longer_than_s: float) -> int:
        """Fail turns stuck in RUNNING past any plausible deadline.

        A worker killed between ``mark_running`` and ``finish`` leaves a row that
        no redelivery will ever resolve, because ``mark_running`` only moves
        QUEUED rows. Without this sweep those turns stay RUNNING forever and the
        client's stream never terminates.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=running_longer_than_s)
        result = await self._db.execute(
            update(Turn)
            .where(Turn.status == TurnStatus.RUNNING, Turn.started_at < cutoff)
            .values(
                status=TurnStatus.DEADLINE_EXCEEDED,
                failure_reason="worker_lost",
                finished_at=datetime.now(timezone.utc),
            )
        )
        return result.rowcount or 0


class UsageRepository:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def record(
        self,
        *,
        user_id: uuid.UUID,
        turn_id: Optional[uuid.UUID],
        provider: str,
        model: str,
        step_name: str,
        prompt_tokens: int,
        completion_tokens: int,
        usd_cost: float,
    ) -> None:
        self._db.add(
            UsageLedger(
                user_id=user_id,
                turn_id=turn_id,
                provider=provider,
                model=model,
                step_name=step_name,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                usd_cost=usd_cost,
            )
        )

    async def spend_since(self, user_id: uuid.UUID, since: datetime) -> dict[str, float]:
        """Authoritative spend for a user. Reconciles the Redis counter."""
        stmt = select(
            func.coalesce(func.sum(UsageLedger.usd_cost), 0),
            func.coalesce(
                func.sum(UsageLedger.prompt_tokens + UsageLedger.completion_tokens), 0
            ),
            func.count(UsageLedger.id),
        ).where(UsageLedger.user_id == user_id, UsageLedger.created_at >= since)
        usd, tokens, calls = (await self._db.execute(stmt)).one()
        return {"usd_cost": float(usd), "tokens": int(tokens), "llm_calls": int(calls)}


class AuditRepository:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def record(
        self,
        *,
        action: str,
        user_id: Optional[uuid.UUID] = None,
        request_id: Optional[str] = None,
        detail: Optional[dict] = None,
    ) -> None:
        """Append a security-relevant event.

        ``detail`` must carry codes, counts and booleans only — never an amount
        or a message body. See coach_core.obs.redact for why.
        """
        self._db.add(
            AuditLog(
                action=action,
                user_id=user_id,
                request_id=request_id,
                detail=detail or {},
            )
        )
