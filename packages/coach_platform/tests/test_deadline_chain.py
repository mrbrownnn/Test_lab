"""The deadline chain, enforced rather than commented.

    llm_read_timeout  <  turn_deadline  <  drain_timeout  <  platform_timeout

The previous design wrote this relationship in a docstring and checked it
nowhere. The defaults it shipped with violated it — a 60s per-call timeout inside
a 45s drain window — so a single slow provider call was enough to make graceful
shutdown fail during a rollout, which is the one moment it exists for.

These tests exist so that configuration cannot drift back into that state
silently.
"""

from __future__ import annotations

import asyncio

import pytest
from coach_core.runtime import DrainWindowTooShort, ShutdownGuard
from coach_core.settings import CoreSettings
from coach_platform.config import WorkerSettings


class TestConfigRefusesAnInvalidChain:
    def test_turn_deadline_must_fit_inside_the_drain_window(self):
        with pytest.raises(ValueError, match="must be <"):
            WorkerSettings(turn_deadline_s=200, drain_timeout_s=150)

    def test_equal_values_are_rejected(self):
        # Equal is not good enough: a turn starting the instant SIGTERM arrives
        # would finish exactly as the process is killed.
        with pytest.raises(ValueError):
            WorkerSettings(turn_deadline_s=150, drain_timeout_s=150)

    def test_valid_chain_constructs(self):
        cfg = WorkerSettings(turn_deadline_s=120, drain_timeout_s=150)
        assert cfg.turn_deadline_s < cfg.drain_timeout_s

    def test_sweep_must_outlast_a_legitimate_turn(self):
        # A sweep shorter than the deadline fails turns that are still running
        # correctly — the monitoring becoming the outage.
        with pytest.raises(ValueError, match="must be >"):
            WorkerSettings(turn_deadline_s=120, drain_timeout_s=150, stalled_turn_sweep_s=60)

    def test_defaults_satisfy_the_whole_chain(self):
        cfg = WorkerSettings()
        core = CoreSettings()
        assert core.llm_read_timeout_s < cfg.turn_deadline_s, (
            "a single model call can consume the entire turn budget"
        )
        assert cfg.turn_deadline_s < cfg.drain_timeout_s
        assert cfg.turn_deadline_s < cfg.stalled_turn_sweep_s


class TestShutdownGuardEnforcesItAgain:
    def test_refuses_a_window_shorter_than_the_work(self):
        # Belt and braces: config validates it, and the runtime object refuses
        # to be constructed wrong even if something bypasses config.
        with pytest.raises(DrainWindowTooShort):
            ShutdownGuard(drain_timeout_s=45, max_unit_duration_s=60)

    def test_accepts_a_valid_pair(self):
        guard = ShutdownGuard(drain_timeout_s=150, max_unit_duration_s=120)
        assert guard.drain_timeout_s == 150


class TestDrainBehaviour:
    async def test_returns_immediately_when_idle(self):
        guard = ShutdownGuard(drain_timeout_s=5, max_unit_duration_s=1)
        assert await guard.wait_for_drain() < 0.5

    async def test_waits_for_in_flight_work(self):
        guard = ShutdownGuard(drain_timeout_s=5, max_unit_duration_s=1)
        guard.enter()

        async def finish_shortly():
            await asyncio.sleep(0.2)
            guard.leave()

        # Reference held: the loop keeps only a weak one, so an unreferenced
        # task can be collected before it runs and the test would hang.
        releaser = asyncio.create_task(finish_shortly())
        waited = await guard.wait_for_drain()

        await releaser
        assert 0.15 <= waited < 1.0, "did not wait for the in-flight unit"

    async def test_gives_up_at_the_timeout(self):
        # Bounded, always. Without a ceiling one stuck turn holds the process
        # alive until the platform kills it hard — losing every OTHER turn that
        # would have finished in time.
        guard = ShutdownGuard(drain_timeout_s=0.3, max_unit_duration_s=0.1)
        guard.enter()  # never left

        waited = await guard.wait_for_drain()

        assert 0.25 <= waited < 1.0

    async def test_returns_as_soon_as_the_last_unit_finishes(self):
        # Event-driven, not a polling loop: it returns the instant work
        # completes rather than up to one poll interval later.
        guard = ShutdownGuard(drain_timeout_s=10, max_unit_duration_s=1)
        guard.enter()
        guard.leave()
        assert await guard.wait_for_drain() < 0.2

    async def test_in_flight_never_goes_negative(self):
        guard = ShutdownGuard(drain_timeout_s=5, max_unit_duration_s=1)
        guard.leave()
        guard.leave()
        assert guard.in_flight == 0


class TestSignalHandling:
    def test_arm_chains_to_the_previous_handler(self):
        import signal

        called: list[int] = []

        def previous(signum, frame):
            called.append(signum)

        original = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, previous)
        try:
            guard = ShutdownGuard(drain_timeout_s=5, max_unit_duration_s=1)
            guard.arm()
            guard.start_draining(signal.SIGTERM, None)

            assert guard.draining is True
            assert called == [signal.SIGTERM], (
                "the server's own handler was not called — the process would "
                "raise its drain flag and then run forever"
            )
        finally:
            signal.signal(signal.SIGTERM, original)

    def test_draining_without_arm_does_not_explode(self):
        guard = ShutdownGuard(drain_timeout_s=5, max_unit_duration_s=1)
        guard.start_draining(15, None)
        assert guard.draining is True
