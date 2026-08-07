"""Database engine and session wiring."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from .config import DatabaseSettings

_engine: Optional[AsyncEngine] = None
_sessionmaker: Optional[async_sessionmaker[AsyncSession]] = None


def init_engine(cfg: DatabaseSettings) -> AsyncEngine:
    """Create the process-wide engine.

    ``pool_pre_ping`` is on because managed Postgres closes idle connections
    behind the pool's back — without it the first request after a quiet period
    fails on a dead connection, which reads as a random 500 rather than as the
    infrastructure event it is.
    """
    global _engine, _sessionmaker
    if _engine is None:
        _engine = create_async_engine(
            str(cfg.database_url),
            pool_size=cfg.db_pool_size,
            max_overflow=cfg.db_max_overflow,
            pool_pre_ping=True,
            pool_recycle=1800,
            echo=cfg.db_echo,
            connect_args={"command_timeout": cfg.db_command_timeout_s},
        )
        _sessionmaker = async_sessionmaker(
            _engine, expire_on_commit=False, class_=AsyncSession
        )
    return _engine


@asynccontextmanager
async def transaction() -> AsyncIterator[AsyncSession]:
    """One transaction, committed on success and rolled back on any exception.

    The unit of work is the request or the turn, not the individual repository
    call. A turn that writes its reply, its usage rows and its final event must
    do all three or none — a committed reply with no usage row is a turn the user
    got for free and the ledger cannot see.
    """
    if _sessionmaker is None:
        raise RuntimeError("init_engine() has not been called")
    async with _sessionmaker() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise


async def dispose_engine() -> None:
    """Close the pool on shutdown."""
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _sessionmaker = None


async def ping() -> bool:
    """Cheap liveness check against the database.

    Used by readiness — and only by readiness. This is one round trip, not a
    query, because a readiness probe runs every few seconds on every replica and
    anything heavier is a self-inflicted load test.
    """
    if _engine is None:
        return False
    try:
        async with _engine.connect() as conn:
            await conn.exec_driver_sql("SELECT 1")
        return True
    except Exception:
        return False
