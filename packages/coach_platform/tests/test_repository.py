"""Repository behaviour.

The properties pinned here are the ones whose absence produces a bug that looks
like something else: an authorisation hole that reads as a caching problem, a
double-charge that reads as a model being expensive, a stream that never
terminates and reads as a frontend hang.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from coach_platform.models import Session, TurnStatus, User
from coach_platform.repository import (
    SessionRepository,
    TurnRepository,
    UsageRepository,
)
from sqlalchemy.ext.asyncio import AsyncSession


class TestSessionOwnership:
    async def test_owner_can_read_their_session(self, db, user, session_row):
        found = await SessionRepository(db).get_owned(session_row.id, user.id)
        assert found is not None

    async def test_another_user_cannot(self, db: AsyncSession, session_row):
        # Ownership is part of the query, not a check afterwards. This is a
        # financial profile; a repository method that can return someone else's
        # row is one forgotten `if` away from disclosure.
        intruder = User(id=uuid.uuid4(), subject="sub-2", issuer="dev")
        db.add(intruder)
        await db.flush()

        assert await SessionRepository(db).get_owned(session_row.id, intruder.id) is None

    async def test_unknown_session_returns_none(self, db, user):
        assert await SessionRepository(db).get_owned(uuid.uuid4(), user.id) is None


class TestSessionState:
    async def test_round_trips_the_core_dict_shape(self, db, session_row):
        repo = SessionRepository(db)
        state = {
            "profile": {"monthly_income": 20_000_000},
            "intent": "savings",
            "budget": {"total_expenses": 8_000_000},
        }
        await repo.save_state(session_row, state)
        await db.flush()

        loaded = await repo.load_state(session_row, history_limit=16, idle_timeout_s=1800)

        assert loaded["profile"]["monthly_income"] == 20_000_000
        assert loaded["intent"] == "savings"
        assert loaded["budget"]["total_expenses"] == 8_000_000

    async def test_history_is_returned_oldest_first(self, db, session_row):
        repo = SessionRepository(db)
        await repo.append_messages(
            session_row.id,
            [("user", "một"), ("assistant", "hai"), ("user", "ba")],
        )
        await db.flush()

        loaded = await repo.load_state(session_row, history_limit=16, idle_timeout_s=1800)

        assert [m["content"] for m in loaded["history"]] == ["một", "hai", "ba"]

    async def test_history_is_capped_to_the_newest_n(self, db, session_row):
        repo = SessionRepository(db)
        await repo.append_messages(session_row.id, [("user", str(i)) for i in range(20)])
        await db.flush()

        loaded = await repo.load_state(session_row, history_limit=5, idle_timeout_s=1800)

        assert len(loaded["history"]) == 5
        assert loaded["history"][-1]["content"] == "19", "newest message was dropped"

    async def test_idle_session_returns_empty_history_but_keeps_the_profile(self, db, session_row):
        # Going to lunch must not delete what the user told us about their
        # finances. What resets is the conversation, not the record.
        repo = SessionRepository(db)
        await repo.save_state(session_row, {"profile": {"monthly_income": 9_000_000}})
        await repo.append_messages(session_row.id, [("user", "cũ")])
        session_row.last_seen_at = datetime.now(UTC) - timedelta(hours=5)
        await db.flush()

        loaded = await repo.load_state(session_row, history_limit=16, idle_timeout_s=1800)

        assert loaded["history"] == []
        assert loaded["profile"]["monthly_income"] == 9_000_000

    async def test_purge_removes_only_stale_sessions(self, db, user):
        fresh = Session(id=uuid.uuid4(), user_id=user.id, profile={}, tool_results={})
        stale = Session(
            id=uuid.uuid4(),
            user_id=user.id,
            profile={},
            tool_results={},
            last_seen_at=datetime.now(UTC) - timedelta(days=90),
        )
        db.add_all([fresh, stale])
        await db.flush()

        removed = await SessionRepository(db).purge_idle(older_than_s=86_400 * 30)

        assert removed == 1
        assert await db.get(Session, fresh.id) is not None


class TestTurnIdempotency:
    async def test_same_key_returns_the_existing_turn(self, db, user, session_row):
        repo = TurnRepository(db)
        first, created_first = await repo.claim_or_create(
            user_id=user.id,
            session_id=session_row.id,
            request_id="r1",
            user_message="phân tích giúp tôi",
            idempotency_key="key-1",
        )
        second, created_second = await repo.claim_or_create(
            user_id=user.id,
            session_id=session_row.id,
            request_id="r2",
            user_message="phân tích giúp tôi",
            idempotency_key="key-1",
        )

        assert created_first is True
        assert created_second is False, "a retry bought a second turn"
        assert first.id == second.id

    async def test_different_keys_create_different_turns(self, db, user, session_row):
        repo = TurnRepository(db)
        a, _ = await repo.claim_or_create(
            user_id=user.id,
            session_id=session_row.id,
            request_id="r1",
            user_message="x",
            idempotency_key="key-1",
        )
        b, created = await repo.claim_or_create(
            user_id=user.id,
            session_id=session_row.id,
            request_id="r2",
            user_message="y",
            idempotency_key="key-2",
        )

        assert created is True
        assert a.id != b.id

    async def test_no_key_always_creates(self, db, user, session_row):
        repo = TurnRepository(db)
        a, _ = await repo.claim_or_create(
            user_id=user.id,
            session_id=session_row.id,
            request_id="r1",
            user_message="x",
            idempotency_key=None,
        )
        b, created = await repo.claim_or_create(
            user_id=user.id,
            session_id=session_row.id,
            request_id="r2",
            user_message="x",
            idempotency_key=None,
        )

        assert created is True
        assert a.id != b.id

    async def test_keys_are_scoped_per_user(self, db: AsyncSession, user, session_row):
        other = User(id=uuid.uuid4(), subject="sub-9", issuer="dev")
        db.add(other)
        await db.flush()
        other_session = Session(id=uuid.uuid4(), user_id=other.id, profile={}, tool_results={})
        db.add(other_session)
        await db.flush()

        repo = TurnRepository(db)
        await repo.claim_or_create(
            user_id=user.id,
            session_id=session_row.id,
            request_id="r1",
            user_message="x",
            idempotency_key="shared",
        )
        _, created = await repo.claim_or_create(
            user_id=other.id,
            session_id=other_session.id,
            request_id="r2",
            user_message="x",
            idempotency_key="shared",
        )

        assert created is True, "one client's key blocked another client's turn"


class TestTurnClaiming:
    async def test_only_one_worker_can_claim_a_turn(self, db, user, session_row):
        # Pub/Sub delivers at least once, so two workers receiving the same turn
        # is normal. Both PAYING for it is not.
        repo = TurnRepository(db)
        turn, _ = await repo.claim_or_create(
            user_id=user.id,
            session_id=session_row.id,
            request_id="r1",
            user_message="x",
            idempotency_key=None,
        )
        await db.flush()

        assert await repo.mark_running(turn.id) is True
        assert await repo.mark_running(turn.id) is False

    async def test_claiming_increments_attempts(self, db, user, session_row):
        repo = TurnRepository(db)
        turn, _ = await repo.claim_or_create(
            user_id=user.id,
            session_id=session_row.id,
            request_id="r1",
            user_message="x",
            idempotency_key=None,
        )
        await db.flush()
        await repo.mark_running(turn.id)
        await db.refresh(turn)

        assert turn.attempts == 1

    async def test_stalled_turns_are_reclaimed(self, db, user, session_row):
        # A worker killed between mark_running and finish leaves a row no
        # redelivery can resolve, because mark_running only moves QUEUED rows.
        # Without the sweep the client's stream never terminates.
        repo = TurnRepository(db)
        turn, _ = await repo.claim_or_create(
            user_id=user.id,
            session_id=session_row.id,
            request_id="r1",
            user_message="x",
            idempotency_key=None,
        )
        await db.flush()
        await repo.mark_running(turn.id)
        turn.started_at = datetime.now(UTC) - timedelta(hours=1)
        await db.flush()

        assert await repo.reclaim_stalled(running_longer_than_s=300) == 1
        await db.refresh(turn)
        assert turn.status is TurnStatus.DEADLINE_EXCEEDED
        assert turn.failure_reason == "worker_lost"

    async def test_healthy_running_turns_are_left_alone(self, db, user, session_row):
        repo = TurnRepository(db)
        turn, _ = await repo.claim_or_create(
            user_id=user.id,
            session_id=session_row.id,
            request_id="r1",
            user_message="x",
            idempotency_key=None,
        )
        await db.flush()
        await repo.mark_running(turn.id)
        await db.flush()

        assert await repo.reclaim_stalled(running_longer_than_s=300) == 0


class TestTurnEvents:
    async def test_sequence_is_assigned_server_side(self, db, user, session_row):
        repo = TurnRepository(db)
        turn, _ = await repo.claim_or_create(
            user_id=user.id,
            session_id=session_row.id,
            request_id="r1",
            user_message="x",
            idempotency_key=None,
        )
        await db.flush()

        for kind in ("step", "step", "done"):
            await repo.append_event(turn.id, kind=kind, payload={})

        events = await repo.events_since(turn.id)
        assert [e.sequence for e in events] == [1, 2, 3]

    async def test_replay_returns_only_what_was_missed(self, db, user, session_row):
        repo = TurnRepository(db)
        turn, _ = await repo.claim_or_create(
            user_id=user.id,
            session_id=session_row.id,
            request_id="r1",
            user_message="x",
            idempotency_key=None,
        )
        await db.flush()
        for i in range(5):
            await repo.append_event(turn.id, kind="step", payload={"i": i})

        missed = await repo.events_since(turn.id, after_sequence=3)

        assert [e.sequence for e in missed] == [4, 5]


class TestUsageLedger:
    async def test_spend_is_summed_over_the_window(self, db, user):
        repo = UsageRepository(db)
        for _ in range(3):
            await repo.record(
                user_id=user.id,
                turn_id=None,
                provider="gemini",
                model="gemini-2.5-flash",
                step_name="router",
                prompt_tokens=1000,
                completion_tokens=500,
                usd_cost=0.002,
            )
        await db.flush()

        totals = await repo.spend_since(user.id, datetime.now(UTC) - timedelta(days=1))

        assert totals["llm_calls"] == 3
        assert totals["tokens"] == 4500
        assert totals["usd_cost"] == pytest.approx(0.006)

    async def test_spend_outside_the_window_is_excluded(self, db, user):
        repo = UsageRepository(db)
        await repo.record(
            user_id=user.id,
            turn_id=None,
            provider="gemini",
            model="m",
            step_name="router",
            prompt_tokens=1000,
            completion_tokens=0,
            usd_cost=0.002,
        )
        await db.flush()

        totals = await repo.spend_since(user.id, datetime.now(UTC) + timedelta(minutes=1))

        assert totals["llm_calls"] == 0
