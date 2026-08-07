"""Request-scoped dependencies: auth, database session, limits.

Everything here runs before a handler sees the request, and the order matters —
see :func:`enforce_turn_limits`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from coach_core import obs
from coach_platform import (
    AuthError,
    Limiter,
    Principal,
    UserRepository,
)
from coach_platform.config import LimitSettings
from coach_platform.db import transaction
from coach_platform.limits import budget_key
from coach_platform.models import User
from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from .state import app_state


async def db_session() -> AsyncIterator[AsyncSession]:
    """One transaction per request."""
    async with transaction() as session:
        yield session


DbSession = Annotated[AsyncSession, Depends(db_session)]


def client_ip(request: Request) -> str:
    """The caller's address, taken from the proxy header only when we set it.

    ``X-Forwarded-For`` is client-controlled unless something in front of us
    overwrites it. Trusting it blindly makes IP rate limiting decorative: an
    attacker sends a different forged value per request and never shares a
    bucket. ``trusted_proxy_count`` says how many hops we actually own, and the
    address is read from the right-hand side inwards past exactly that many.
    """
    hops = app_state().trusted_proxy_count
    if hops:
        forwarded = request.headers.get("X-Forwarded-For", "")
        chain = [part.strip() for part in forwarded.split(",") if part.strip()]
        if len(chain) >= hops:
            return chain[-hops]
    return request.client.host if request.client else "unknown"


async def require_principal(
    authorization: Annotated[str | None, Header()] = None,
) -> Principal:
    """Verify the bearer token.

    Raises:
        HTTPException: 401. The body says "invalid token" and nothing more —
            distinguishing "expired" from "wrong audience" for an
            unauthenticated caller is free reconnaissance.
    """
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            detail="missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return app_state().verifier.verify(authorization.split(" ", 1)[1].strip())
    except AuthError as exc:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            detail="invalid token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


CurrentPrincipal = Annotated[Principal, Depends(require_principal)]


async def current_user(principal: CurrentPrincipal, db: DbSession) -> User:
    """The database row behind the verified token, created on first sight."""
    user = await UserRepository(db).upsert_from_claims(
        issuer=principal.issuer,
        subject=principal.subject,
        display_name=principal.display_name,
    )
    if user.disabled:
        # 403, not 401: the token is perfectly valid, the account is not
        # permitted. A 401 would send a well-behaved client into a token-refresh
        # loop that can never succeed.
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="account disabled")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


async def enforce_read_limits(request: Request, user: CurrentUser) -> None:
    """Cheap per-user limit for read endpoints."""
    state = app_state()
    decision = await state.limiter.check_rate(
        f"read:{user.id}",
        capacity=state.limits.read_burst,
        refill_per_second=state.limits.read_refill_per_second,
    )
    if not decision.allowed:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail="too many requests",
            headers=decision.headers(),
        )


async def enforce_turn_limits(request: Request, user: CurrentUser) -> float:
    """Rate-limit and budget-reserve before a turn is allowed to be queued.

    Returns:
        The number of tokens reserved, so the worker can settle the difference
        once the real cost is known.

    Raises:
        HTTPException: 429 when the rate limit rejects, 402 when the budget does.

    The order is deliberate:

    1. **Rate limit first.** It is one Redis round trip and rejects the cheapest
       attacks soonest.
    2. **Budget reservation second**, and BEFORE the turn is queued. Charging
       after the work is done enforces the limit one turn late — and one turn is
       up to five model calls, which is enough for a loop to stay permanently
       one step ahead of its own ceiling.

    402 rather than 429 for the budget: 429 means "slow down", and a client that
    slows down still never gets through. 402 means "this will not succeed until
    something changes", which is the true statement.
    """
    state = app_state()

    rate = await state.limiter.check_rate(
        f"turn:{user.id}",
        capacity=user.daily_turn_limit or state.limits.turn_burst,
        refill_per_second=state.limits.turn_refill_per_second,
    )
    if not rate.allowed:
        obs.log("rate_limited", severity="WARNING", user_id=str(user.id), scope="turn")
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail="too many turns, slow down",
            headers=rate.headers(),
        )

    reserved = float(state.limits.estimated_tokens_per_turn)
    budget = await state.limiter.charge_budget(
        budget_key(user.id),
        amount=reserved,
        limit=float(user.daily_token_budget or state.limits.daily_token_budget),
    )
    if not budget.allowed:
        obs.log(
            "budget_exhausted",
            severity="WARNING",
            user_id=str(user.id),
            # Counts, not amounts of money. Same rule as everywhere else.
            used_tokens=int(budget.used),
            limit_tokens=int(budget.limit),
        )
        raise HTTPException(
            status.HTTP_402_PAYMENT_REQUIRED,
            detail="daily usage limit reached",
            headers={"X-Budget-Remaining": str(int(budget.remaining))},
        )

    return reserved


def enforce_ip_limits(limiter: Limiter, limits: LimitSettings):
    """Pre-authentication limit, applied in middleware.

    Runs before token verification so an unauthenticated flood cannot reach the
    verifier — which does public-key cryptography per request — at full rate.
    """

    async def check(ip: str) -> None:
        decision = await limiter.check_rate(
            f"ip:{ip}",
            capacity=limits.ip_burst,
            refill_per_second=limits.ip_refill_per_second,
        )
        if not decision.allowed:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                detail="too many requests",
                headers=decision.headers(),
            )

    return check
