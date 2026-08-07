"""Rate limiting and spend budgets.

**Why this module is the most important security control in the system.**

The threat model in docs/adr/0004-threat-model.md spends most of its length on
prompt injection — an attacker crafting a message that forces the router to pick
``full`` and burn four model calls instead of one. That is real, and it is the
smaller problem. An endpoint with no rate limit and no budget can be drained with
``while true; do curl ...; done``, no injection required, and the bill lands on
whoever owns the API key.

``max_analysis_calls`` caps calls *within one turn*. It does not cap turns, and
it does not count tokens — and cost is calls × context, where context grows with
conversation length. Forty turns cost far more than three at identical
``max_analysis_calls``. So there are two independent limits here:

    rate limit    how OFTEN  — protects latency and capacity
    token budget  how MUCH   — protects the bill

Both are enforced before the turn is queued, because refusing after the model
calls have happened is not refusing.

**Why Redis rather than Postgres.** These are read and written on every request
and are worthless if stale. A token bucket in Postgres means a write transaction
per request on the hot path, and per-replica in-memory counters silently multiply
every limit by the replica count.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Optional, Protocol

from redis.asyncio import Redis

# Atomic token bucket. Lua because the read-modify-write must not interleave:
# with a plain GET/SET, two concurrent requests both read the same remaining
# count and both proceed, which is exactly the burst the limiter exists to stop.
#
# KEYS[1] bucket   ARGV: capacity, refill_per_second, now, cost
# Returns {allowed, remaining_after, retry_after_seconds}
_TOKEN_BUCKET_LUA = """
local capacity   = tonumber(ARGV[1])
local refill     = tonumber(ARGV[2])
local now        = tonumber(ARGV[3])
local cost       = tonumber(ARGV[4])

local state   = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens  = tonumber(state[1])
local last    = tonumber(state[2])

if tokens == nil then
  tokens = capacity
  last = now
end

tokens = math.min(capacity, tokens + (now - last) * refill)

local allowed = 0
local retry_after = 0
if tokens >= cost then
  allowed = 1
  tokens = tokens - cost
else
  retry_after = (cost - tokens) / refill
end

redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now)
-- Expire an idle bucket rather than keeping a key per user forever. Two full
-- refill periods is long enough that an expiring bucket is always a full one,
-- so eviction can never hand out free capacity.
redis.call('EXPIRE', KEYS[1], math.ceil(capacity / refill * 2) + 1)

return {allowed, math.floor(tokens), math.ceil(retry_after)}
"""

# Atomic spend-and-check against a rolling daily budget.
#
# KEYS[1] counter   ARGV: limit, amount, ttl_seconds
# Returns {allowed, used_after, limit}
_BUDGET_LUA = """
local limit  = tonumber(ARGV[1])
local amount = tonumber(ARGV[2])
local ttl    = tonumber(ARGV[3])

local used = tonumber(redis.call('GET', KEYS[1]) or '0')
if used + amount > limit then
  return {0, used, limit}
end

local new_used = redis.call('INCRBYFLOAT', KEYS[1], amount)
if redis.call('TTL', KEYS[1]) < 0 then
  redis.call('EXPIRE', KEYS[1], ttl)
end
return {1, tonumber(new_used), limit}
"""


@dataclass(frozen=True)
class RateDecision:
    """Outcome of a rate-limit check."""

    allowed: bool
    remaining: int
    retry_after_s: int

    def headers(self) -> dict[str, str]:
        """Standard rate-limit response headers.

        Returned on allowed requests too. A client that only learns its limit at
        the moment it is refused cannot pace itself, so it will keep hitting the
        wall — polite clients need the numbers before they need the 429.
        """
        out = {"RateLimit-Remaining": str(self.remaining)}
        if not self.allowed:
            out["Retry-After"] = str(max(self.retry_after_s, 1))
        return out


@dataclass(frozen=True)
class BudgetDecision:
    """Outcome of a spend check."""

    allowed: bool
    used: float
    limit: float

    @property
    def remaining(self) -> float:
        return max(0.0, self.limit - self.used)


class Clock(Protocol):
    def __call__(self) -> float: ...


class Limiter:
    """Token-bucket rate limiting and daily spend budgets, backed by Redis."""

    def __init__(self, redis: Redis, *, clock: Optional[Clock] = None) -> None:
        self._redis = redis
        self._clock = clock or time.time
        self._bucket = redis.register_script(_TOKEN_BUCKET_LUA)
        self._budget = redis.register_script(_BUDGET_LUA)

    async def check_rate(
        self, key: str, *, capacity: int, refill_per_second: float, cost: int = 1
    ) -> RateDecision:
        """Consume ``cost`` tokens from ``key``'s bucket.

        Args:
            key: Bucket identity — normally ``user:<id>`` or ``ip:<addr>``.
            capacity: Burst size. Also the steady-state limit over one refill
                period.
            refill_per_second: Sustained rate.
            cost: Tokens this request consumes. A turn costs more than a status
                poll, and charging both the same either throttles polling into
                uselessness or lets turns through far too fast.

        Returns:
            A decision. Callers must not proceed when ``allowed`` is False.
        """
        allowed, remaining, retry_after = await self._bucket(
            keys=[f"rl:{key}"],
            args=[capacity, refill_per_second, self._clock(), cost],
        )
        return RateDecision(
            allowed=bool(allowed), remaining=int(remaining), retry_after_s=int(retry_after)
        )

    async def charge_budget(
        self, key: str, *, amount: float, limit: float, window_s: int = 86_400
    ) -> BudgetDecision:
        """Reserve ``amount`` against a rolling budget, atomically.

        Args:
            key: Budget identity, normally ``tokens:<user_id>:<date>``.
            amount: What to charge. For a pre-flight reservation this is an
                ESTIMATE of the turn's cost; :meth:`settle_budget` corrects it
                afterwards.
            limit: The ceiling.
            window_s: Budget window in seconds.

        Returns:
            A decision. Rejected requests are not charged.

        Note:
            Reserve-then-settle rather than charge-after. Charging after means
            the limit is enforced one turn late, and one turn is up to five model
            calls — enough for a loop to stay permanently one step ahead of its
            own budget.
        """
        allowed, used, ceiling = await self._budget(
            keys=[f"budget:{key}"], args=[limit, amount, window_s]
        )
        return BudgetDecision(
            allowed=bool(allowed), used=float(used), limit=float(ceiling)
        )

    async def settle_budget(self, key: str, *, estimated: float, actual: float) -> None:
        """Correct a reservation once the real cost is known.

        Only ever adjusts by the difference, so a crash between reserve and
        settle leaves the user over-charged rather than under-charged. That is
        the right direction to fail: an over-charge is visible and refundable, an
        under-charge is an unbounded hole.
        """
        delta = actual - estimated
        if delta:
            await self._redis.incrbyfloat(f"budget:{key}", delta)

    async def peek_budget(self, key: str) -> float:
        """Current usage without charging anything."""
        raw = await self._redis.get(f"budget:{key}")
        return float(raw) if raw else 0.0


def budget_key(user_id: Any, *, now: Optional[Any] = None) -> str:
    """The daily token-budget key for a user.

    Defined ONCE and imported by both the gateway (which reserves) and the worker
    (which settles). Two copies of this expression is a bug waiting for its first
    edit: the reservation and the settlement would silently address different
    keys, every user would drift permanently upward against their limit, and
    nothing would report an error.

    The UTC date is part of the key rather than a rolling window, so the counter
    resets by expiry instead of by a scheduled job — one fewer thing that can
    fail quietly and leave every account stuck at its ceiling.
    """
    from datetime import datetime, timezone

    stamp = now or datetime.now(timezone.utc)
    return f"tokens:{user_id}:{stamp:%Y-%m-%d}"
