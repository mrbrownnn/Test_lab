"""Graceful shutdown: what the process does between the signal and the exit.

On redeploy the platform sends SIGTERM and waits before killing the process. An
app that ignores it cuts every in-flight turn mid-sentence.

This service is heavier than most: one full analysis is several sequential model
calls over tens of seconds, so a signal almost always lands in the middle of one.

The correct sequence::

    SIGTERM arrives
      → draining = True
      → /readyz returns 503 IMMEDIATELY   (platform stops routing new traffic here)
      → /healthz still returns 200        (503 here means "restart me", which is wrong)
      → refuse NEW work, keep in-flight work
      → wait for in_flight to reach 0, up to drain_timeout_s
      → call uvicorn's original handler → process exits 0

**The invariant this module exists to hold:**

    longest single turn  <  drain_timeout_s  <  platform health-check timeout

The left-hand side is not a comment here. :class:`ShutdownGuard` refuses to arm
when the configured turn deadline does not fit inside the drain window, because a
drain window shorter than the work it is draining is not a drain window — it is a
slower kill. See ``services/worker/worker/config.py`` for where the turn deadline
comes from.

Windows note: SIGTERM is close to meaningless for a bare ``python`` process on
Windows. Verify with ``docker stop``; the container is Linux either way.
"""

from __future__ import annotations

import asyncio
import signal
import time
from collections.abc import Callable
from typing import Any

from coach_core import obs


class DrainWindowTooShort(ValueError):
    """The drain window cannot contain the longest unit of work it must drain."""


class ShutdownGuard:
    """Process lifecycle state and the in-flight request count.

    Attributes:
        draining: True once a shutdown signal has been received. Readiness reads
            this.
        in_flight: Number of units of work currently being processed.
        drain_timeout_s: How long to keep serving after the signal.
    """

    def __init__(self, drain_timeout_s: float, max_unit_duration_s: float) -> None:
        """
        Args:
            drain_timeout_s: Seconds to keep serving in-flight work after SIGTERM.
            max_unit_duration_s: The longest a single unit of work may take —
                the worker's turn deadline, or the gateway's request timeout.
                Passed in rather than imported so this module has no opinion
                about which service is using it.

        Raises:
            DrainWindowTooShort: ``max_unit_duration_s >= drain_timeout_s``.
                Constructing an invalid pair is the bug; catching it here means
                the process refuses to start rather than discovering it during a
                production rollout.
        """
        if max_unit_duration_s >= drain_timeout_s:
            raise DrainWindowTooShort(
                f"max_unit_duration_s={max_unit_duration_s} must be < "
                f"drain_timeout_s={drain_timeout_s}; otherwise a single unit of "
                f"work cannot finish inside the drain window."
            )
        self.draining = False
        self.in_flight = 0
        self.drain_timeout_s = drain_timeout_s
        self.max_unit_duration_s = max_unit_duration_s
        self.started_at = time.monotonic()
        self._previous: dict[int, Any] = {}
        self._idle = asyncio.Event()
        self._idle.set()

    # ── State ────────────────────────────────────────────────────────────

    @property
    def uptime_s(self) -> float:
        return round(time.monotonic() - self.started_at, 1)

    def enter(self) -> None:
        """Mark one unit of work as started."""
        self.in_flight += 1
        self._idle.clear()

    def leave(self) -> None:
        """Mark one unit of work as finished. Never lets in_flight go negative."""
        self.in_flight = max(0, self.in_flight - 1)
        if self.in_flight == 0:
            self._idle.set()

    # ── Signals ──────────────────────────────────────────────────────────

    def start_draining(self, signum: int | None = None, frame: Any = None) -> None:
        """Signal handler: raise the drain flag, then hand back to uvicorn.

        Args:
            signum: The signal number, e.g. ``signal.SIGTERM``.
            frame: Stack frame at the point of interruption. Unused.

        Note:
            A signal has exactly one handler. Registering ours overwrites
            uvicorn's — the thing actually responsible for stopping the server.
            Failing to chain to it means the app raises its "shutting down" flag
            and then runs forever, until the platform loses patience and kills it
            hard. That is precisely the outcome this class exists to avoid.

            Nothing heavy happens here: no network, no file I/O, no ``await``. A
            signal handler runs between bytecodes.
        """
        self.draining = True
        previous: Callable | None = self._previous.get(signum)  # type: ignore[assignment]
        if callable(previous):
            previous(signum, frame)

    def arm(self) -> None:
        """Install :meth:`start_draining` for SIGTERM and SIGINT, chaining the
        handler that was already there.

        Must be called AFTER the server has installed its own handlers — from a
        lifespan startup hook, not at import. Called earlier, the handler it
        remembers is Python's default and the server overwrites ours immediately
        afterwards.

        Raises:
            ValueError: Not on the main thread. ``signal.signal`` is main-thread
                only; TestClient and notebooks are not. Callers should log this
                rather than swallow it — in production it means graceful shutdown
                is not active.
        """
        for sig in (signal.SIGTERM, signal.SIGINT):
            # Order matters: remember the existing handler BEFORE overwriting it.
            # Reversed, what we "remember" is our own handler, and start_draining
            # calls itself forever.
            self._previous[sig] = signal.getsignal(sig)
            signal.signal(sig, self.start_draining)

    # ── Drain ────────────────────────────────────────────────────────────

    async def wait_for_drain(self, timeout_s: float | None = None) -> float:
        """Wait for in-flight work to finish, bounded by the drain timeout.

        Args:
            timeout_s: Override the configured ``drain_timeout_s``.

        Returns:
            Seconds actually waited, to 2 decimal places. Logged on shutdown so
            the drain window can be tuned from measurements rather than guesses.

        Note:
            Event-driven rather than a polling loop: it returns the instant the
            last request finishes instead of up to one poll interval later, and
            it burns no CPU while a container is being torn down.
        """
        budget = self.drain_timeout_s if timeout_s is None else timeout_s
        started = time.monotonic()
        try:
            await asyncio.wait_for(self._idle.wait(), timeout=budget)
        except TimeoutError:
            obs.log(
                "drain_timeout",
                severity="WARNING",
                in_flight=self.in_flight,
                waited_s=round(time.monotonic() - started, 2),
                budget_s=budget,
            )
        return round(time.monotonic() - started, 2)
