"""Rate limits and spend budgets.

These are the controls that stand between a public endpoint and somebody else's
API bill, so the properties worth pinning are the ones that fail quietly:
atomicity under concurrency, and which direction the system errs when a process
dies mid-charge.

Uses fakeredis, which executes real Lua — a mock would test the assertions rather
than the scripts.
"""

from __future__ import annotations

import asyncio

import pytest
from coach_platform.limits import Limiter
from fakeredis import FakeAsyncRedis


@pytest.fixture
async def redis():
    client = FakeAsyncRedis(decode_responses=True)
    yield client
    await client.aclose()


class FakeClock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestTokenBucket:
    async def test_allows_up_to_capacity_then_refuses(self, redis):
        limiter = Limiter(redis, clock=FakeClock())
        for _ in range(3):
            assert (await limiter.check_rate("u1", capacity=3, refill_per_second=1)).allowed

        blocked = await limiter.check_rate("u1", capacity=3, refill_per_second=1)
        assert not blocked.allowed
        assert blocked.retry_after_s >= 1

    async def test_refills_over_time(self, redis):
        clock = FakeClock()
        limiter = Limiter(redis, clock=clock)
        for _ in range(3):
            await limiter.check_rate("u1", capacity=3, refill_per_second=1)

        clock.advance(2)
        assert (await limiter.check_rate("u1", capacity=3, refill_per_second=1)).allowed

    async def test_never_refills_above_capacity(self, redis):
        clock = FakeClock()
        limiter = Limiter(redis, clock=clock)
        await limiter.check_rate("u1", capacity=3, refill_per_second=1)
        clock.advance(10_000)  # a very long idle period

        for _ in range(3):
            assert (await limiter.check_rate("u1", capacity=3, refill_per_second=1)).allowed
        assert not (await limiter.check_rate("u1", capacity=3, refill_per_second=1)).allowed

    async def test_buckets_are_per_key(self, redis):
        limiter = Limiter(redis, clock=FakeClock())
        for _ in range(3):
            await limiter.check_rate("u1", capacity=3, refill_per_second=1)
        assert (await limiter.check_rate("u2", capacity=3, refill_per_second=1)).allowed

    async def test_concurrent_requests_cannot_exceed_capacity(self, redis):
        # The reason the bucket is a Lua script. With a read-modify-write in
        # Python, concurrent callers all read the same remaining count and all
        # proceed — the exact burst the limiter exists to prevent.
        limiter = Limiter(redis, clock=FakeClock())
        results = await asyncio.gather(
            *[limiter.check_rate("u1", capacity=5, refill_per_second=1) for _ in range(20)]
        )
        assert sum(r.allowed for r in results) == 5

    async def test_cost_charges_more_than_one_token(self, redis):
        # A turn is not a status poll. Charging both the same either throttles
        # polling into uselessness or lets turns through far too fast.
        limiter = Limiter(redis, clock=FakeClock())
        assert (await limiter.check_rate("u1", capacity=10, refill_per_second=1, cost=8)).allowed
        assert not (
            await limiter.check_rate("u1", capacity=10, refill_per_second=1, cost=8)
        ).allowed

    async def test_headers_present_on_allowed_requests_too(self, redis):
        limiter = Limiter(redis, clock=FakeClock())
        decision = await limiter.check_rate("u1", capacity=3, refill_per_second=1)
        # A client that only learns its limit when refused cannot pace itself.
        assert "RateLimit-Remaining" in decision.headers()
        assert "Retry-After" not in decision.headers()

    async def test_retry_after_present_when_refused(self, redis):
        limiter = Limiter(redis, clock=FakeClock())
        for _ in range(3):
            await limiter.check_rate("u1", capacity=3, refill_per_second=1)
        refused = await limiter.check_rate("u1", capacity=3, refill_per_second=1)
        assert int(refused.headers()["Retry-After"]) >= 1


class TestBudget:
    async def test_charges_accumulate(self, redis):
        limiter = Limiter(redis)
        first = await limiter.charge_budget("u1", amount=100, limit=250)
        second = await limiter.charge_budget("u1", amount=100, limit=250)
        assert first.allowed and second.allowed
        assert second.used == pytest.approx(200)

    async def test_refuses_when_the_charge_would_exceed_the_limit(self, redis):
        limiter = Limiter(redis)
        await limiter.charge_budget("u1", amount=200, limit=250)
        refused = await limiter.charge_budget("u1", amount=100, limit=250)
        assert not refused.allowed

    async def test_refused_charge_is_not_applied(self, redis):
        # A refused request must not consume budget, or a client in a retry loop
        # burns its own quota faster by being refused than by succeeding.
        limiter = Limiter(redis)
        await limiter.charge_budget("u1", amount=200, limit=250)
        await limiter.charge_budget("u1", amount=100, limit=250)
        assert await limiter.peek_budget("u1") == pytest.approx(200)

    async def test_concurrent_charges_cannot_overshoot(self, redis):
        limiter = Limiter(redis)
        results = await asyncio.gather(
            *[limiter.charge_budget("u1", amount=10, limit=50) for _ in range(20)]
        )
        assert sum(r.allowed for r in results) == 5
        assert await limiter.peek_budget("u1") == pytest.approx(50)

    async def test_settle_refunds_an_overestimate(self, redis):
        limiter = Limiter(redis)
        await limiter.charge_budget("u1", amount=6000, limit=100_000)
        await limiter.settle_budget("u1", estimated=6000, actual=2100)
        assert await limiter.peek_budget("u1") == pytest.approx(2100)

    async def test_settle_collects_an_underestimate(self, redis):
        limiter = Limiter(redis)
        await limiter.charge_budget("u1", amount=6000, limit=100_000)
        await limiter.settle_budget("u1", estimated=6000, actual=9000)
        assert await limiter.peek_budget("u1") == pytest.approx(9000)

    async def test_crash_between_reserve_and_settle_overcharges(self, redis):
        # Reserve-then-settle is chosen so that a lost settle leaves the user
        # OVER-charged. An over-charge is visible and refundable; an under-charge
        # is an unbounded hole that a crash loop can widen indefinitely.
        limiter = Limiter(redis)
        await limiter.charge_budget("u1", amount=6000, limit=100_000)
        # ...worker dies here, settle never runs.
        assert await limiter.peek_budget("u1") == pytest.approx(6000)

    async def test_budgets_are_per_key(self, redis):
        limiter = Limiter(redis)
        await limiter.charge_budget("u1", amount=50, limit=50)
        assert (await limiter.charge_budget("u2", amount=50, limit=50)).allowed

    async def test_remaining_never_goes_negative(self, redis):
        limiter = Limiter(redis)
        decision = await limiter.charge_budget("u1", amount=50, limit=50)
        assert decision.remaining == 0
