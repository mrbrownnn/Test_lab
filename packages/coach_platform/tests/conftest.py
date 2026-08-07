"""Test fixtures.

Repositories run against SQLite here rather than a live Postgres, which is what
the dialect variants in ``models.py`` are for. Anything genuinely
Postgres-specific — the partial unique index, ``ON CONFLICT`` — is marked
``postgres_only`` and runs in CI against a real instance.
"""

from __future__ import annotations

import uuid
from typing import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from coach_platform.models import Base, Session, User


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "postgres_only: needs a live Postgres, skipped on SQLite"
    )


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with maker() as session:
        yield session
    await engine.dispose()


@pytest.fixture
async def user(db: AsyncSession) -> User:
    row = User(id=uuid.uuid4(), subject="sub-1", issuer="dev", display_name="Thanh")
    db.add(row)
    await db.flush()
    return row


@pytest.fixture
async def session_row(db: AsyncSession, user: User) -> Session:
    row = Session(id=uuid.uuid4(), user_id=user.id, profile={}, tool_results={})
    db.add(row)
    await db.flush()
    return row
