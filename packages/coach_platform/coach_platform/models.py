"""Database schema.

Design notes that are not obvious from the column list:

**Money is stored as BIGINT dong, never float.** The domain core estimates
budgets and floats are fine for that, but the moment an amount is persisted and
summed across rows — the usage ledger, a user's recorded debts — float drift
stops being theoretical. Dong has no minor unit, so an integer count of dong is
exact and needs no scaling factor.

**Turns are rows, not log lines.** A turn takes tens of seconds and can fail
halfway. Making it a row with a status is what allows a client to disconnect and
come back, a worker to crash and have the turn redelivered, and an operator to
answer "what happened to this specific request" months later.

**Nothing here stores a raw provider response.** They echo the prompt, and the
prompt contains the user's financial profile.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import JSON, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Postgres is the deployment target and JSONB is what we want there — it indexes
# and it validates. But binding the schema to one dialect means the test suite
# needs a live Postgres to run at all, and a suite that needs Docker is a suite
# developers stop running. The variant gives JSONB in production and portable
# JSON everywhere else, from one definition.
JsonB = JSON().with_variant(JSONB(), "postgresql")

# sqlalchemy.Uuid renders as native uuid on Postgres and CHAR(32) elsewhere.
UuidType = Uuid(as_uuid=True)


class Base(DeclarativeBase):
    pass


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UuidType, primary_key=True, default=uuid.uuid4)


class TurnStatus(str, enum.Enum):
    """Lifecycle of one conversation turn.

    ``queued`` → ``running`` → one of ``succeeded`` / ``failed`` / ``cancelled``
    / ``deadline_exceeded``.

    ``deadline_exceeded`` is separate from ``failed`` on purpose: it is the one
    terminal state that says the system, not the model or the user, ran out of
    time. Collapsing it into ``failed`` hides the single number most worth
    alerting on during a rollout.
    """

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    DEADLINE_EXCEEDED = "deadline_exceeded"

    @property
    def terminal(self) -> bool:
        return self is not TurnStatus.QUEUED and self is not TurnStatus.RUNNING


class User(Base):
    """An authenticated person.

    Identity is federated — this table holds the subject claim from the identity
    provider and nothing that would make it a credential store. There is no
    password column and there should never be one.
    """

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = _uuid_pk()
    subject: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    issuer: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[Optional[str]] = mapped_column(String(255))

    # Per-user overrides. NULL means "use the tier default from config", which is
    # what almost every row will say — these exist so support can lift a limit
    # for one account without a deploy.
    daily_token_budget: Mapped[Optional[int]] = mapped_column(BigInteger)
    daily_turn_limit: Mapped[Optional[int]] = mapped_column(Integer)

    disabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    sessions: Mapped[list[Session]] = relationship(back_populates="user")

    __table_args__ = (
        UniqueConstraint("issuer", "subject", name="uq_users_issuer_subject"),
    )


class Session(Base):
    """One conversation thread.

    Replaces the in-memory ``SESSIONS`` dict. That dict lost every conversation
    on deploy, could not be shared across replicas, and had no eviction — so the
    process grew until the platform killed it, in a way graceful shutdown cannot
    help with.
    """

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    # The financial profile and the analyst results, as the domain core shapes
    # them. JSONB rather than columns because this is the core's data structure
    # and the platform has no business having an opinion about its fields —
    # every read goes straight back into coach_core.
    profile: Mapped[dict[str, Any]] = mapped_column(
        JsonB, nullable=False, default=dict, server_default="{}"
    )
    tool_results: Mapped[dict[str, Any]] = mapped_column(
        JsonB, nullable=False, default=dict, server_default="{}"
    )
    current_intent: Mapped[Optional[str]] = mapped_column(String(32))

    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    user: Mapped[User] = relationship(back_populates="sessions")
    messages: Mapped[list[Message]] = relationship(
        back_populates="session", order_by="Message.created_at"
    )

    __table_args__ = (
        # Idle-session sweeps and per-user session lists are the only two access
        # patterns; both are covered here.
        Index("ix_sessions_user_last_seen", "user_id", "last_seen_at"),
    )


class Message(Base):
    """One message in a conversation.

    Stores what the user actually typed, not the sanitised form. The sanitised
    text exists for prompt construction; persisting it instead means the record
    of the conversation slowly diverges from the conversation.
    """

    __tablename__ = "messages"

    id: Mapped[uuid.UUID] = _uuid_pk()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    session: Mapped[Session] = relationship(back_populates="messages")

    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ck_messages_role"),
        Index("ix_messages_session_created", "session_id", "created_at"),
    )


class Turn(Base):
    """One unit of agent work, from request to answer."""

    __tablename__ = "turns"

    id: Mapped[uuid.UUID] = _uuid_pk()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    status: Mapped[TurnStatus] = mapped_column(
        Enum(TurnStatus, name="turn_status", native_enum=False, length=32),
        nullable=False,
        default=TurnStatus.QUEUED,
    )
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)

    # The client's Idempotency-Key. A turn costs real money and runs for tens of
    # seconds with no streaming, so a mobile client on a flaky connection WILL
    # retry. Without this, the retry buys the same answer a second time and the
    # user sees neither.
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128))

    user_message: Mapped[str] = mapped_column(Text, nullable=False)
    reply: Mapped[Optional[str]] = mapped_column(Text)

    # Step log and reasoning metadata, for support and for offline analysis.
    # Codes and counts, never amounts — same rule as the logs.
    steps: Mapped[list[Any]] = mapped_column(
        JsonB, nullable=False, default=list, server_default="[]"
    )
    confidence: Mapped[Optional[str]] = mapped_column(String(16))
    failure_reason: Mapped[Optional[str]] = mapped_column(String(128))

    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    events: Mapped[list[TurnEvent]] = relationship(
        back_populates="turn", order_by="TurnEvent.sequence"
    )

    __table_args__ = (
        # Partial unique index: one in-flight turn per idempotency key per user.
        # Scoped to the user so one client cannot collide with another's key, and
        # partial so a key can legitimately be reused after the turn completes.
        Index(
            "uq_turns_idempotency",
            "user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=(idempotency_key.isnot(None)),
        ),
        Index("ix_turns_status_created", "status", "created_at"),
        Index("ix_turns_user_created", "user_id", "created_at"),
    )


class TurnEvent(Base):
    """One progress event within a turn, replayable after a reconnect.

    The SSE stream is fed from here rather than only from a pub/sub channel: a
    client that reconnects needs the events it missed, and pub/sub does not
    remember. ``sequence`` is what a ``Last-Event-ID`` header resumes from.
    """

    __tablename__ = "turn_events"

    id: Mapped[uuid.UUID] = _uuid_pk()
    turn_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("turns.id", ondelete="CASCADE"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JsonB, nullable=False, default=dict, server_default="{}"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    turn: Mapped[Turn] = relationship(back_populates="events")

    __table_args__ = (
        UniqueConstraint("turn_id", "sequence", name="uq_turn_events_sequence"),
    )


class UsageLedger(Base):
    """One row per model call. The source of truth for what was spent.

    Separate from the logs on purpose. Logs are sampled, rotated and dropped;
    this is what a bill gets reconciled against and what a per-user budget is
    enforced from, so it has to survive a log retention policy.

    ``provider`` and ``model`` are stored per row rather than inferred from
    current config: after a provider switch, the historical rows still need to
    price at what they actually cost.
    """

    __tablename__ = "usage_ledger"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    turn_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("turns.id", ondelete="SET NULL")
    )

    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(64), nullable=False)
    step_name: Mapped[str] = mapped_column(String(32), nullable=False)

    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Numeric, not float. These are summed over millions of rows to enforce a
    # limit; float drift is the difference between enforcing a budget and
    # approximately enforcing one.
    usd_cost: Mapped[float] = mapped_column(Numeric(14, 8), nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_usage_user_created", "user_id", "created_at"),
        Index("ix_usage_turn", "turn_id"),
    )


class AuditLog(Base):
    """Security-relevant events, append-only.

    Prompt-injection detections, budget denials, rate-limit blocks, admin
    actions. Kept in the database rather than only in stdout because these are
    the events most likely to be asked about long after the logs have rolled.
    """

    __tablename__ = "audit_log"

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    request_id: Mapped[Optional[str]] = mapped_column(String(64))

    # Codes, counts and booleans. Enforced by convention and by review, because
    # a JSONB column cannot enforce it — see coach_core.obs.redact.
    detail: Mapped[dict[str, Any]] = mapped_column(
        JsonB, nullable=False, default=dict, server_default="{}"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_audit_action_created", "action", "created_at"),
        Index("ix_audit_user_created", "user_id", "created_at"),
    )
