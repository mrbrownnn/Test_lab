"""Live turn events: Redis pub/sub fan-out for the SSE stream.

Two channels carry the same events, and both are needed:

    Postgres (turn_events)  durable, replayable, ordered
    Redis pub/sub           live, fan-out, lossy

A client streaming a turn is attached to a gateway replica that is almost never
the worker running it. Pub/sub is what crosses that gap. But pub/sub does not
remember: a client that reconnects three seconds later has permanently missed
whatever happened in between, and "permanently missed" on a turn that costs money
is not acceptable. So the stream is served as replay-then-subscribe — read
everything after ``Last-Event-ID`` from the database, then attach to the live
channel.

The overlap between the two is handled by sequence number, not by timing.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from redis.asyncio import Redis


@dataclass(frozen=True)
class LiveEvent:
    """One event as it travels over pub/sub."""

    turn_id: uuid.UUID
    sequence: int
    kind: str
    payload: dict[str, Any]

    def encode(self) -> str:
        return json.dumps(
            {
                "turn_id": str(self.turn_id),
                "sequence": self.sequence,
                "kind": self.kind,
                "payload": self.payload,
            }
        )

    @classmethod
    def decode(cls, raw: str | bytes) -> LiveEvent:
        data = json.loads(raw)
        return cls(
            turn_id=uuid.UUID(data["turn_id"]),
            sequence=int(data["sequence"]),
            kind=data["kind"],
            payload=data.get("payload") or {},
        )

    def to_sse(self) -> str:
        """Render as a Server-Sent Events frame.

        ``id:`` is the sequence number, which is what the browser sends back in
        ``Last-Event-ID`` on an automatic reconnect. That single field is what
        makes resumption work without any client-side bookkeeping.
        """
        return (
            f"id: {self.sequence}\n"
            f"event: {self.kind}\n"
            f"data: {json.dumps(self.payload, ensure_ascii=False)}\n\n"
        )


def channel_for(turn_id: uuid.UUID) -> str:
    return f"turn:{turn_id}"


class EventBus:
    """Publishes and subscribes to live turn events."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def publish(self, event: LiveEvent) -> None:
        """Fan an event out to whoever is currently streaming this turn.

        Fire and forget. A failure here must never fail the turn: the durable
        copy is already in Postgres, so the worst case is a client that sees the
        event on its next reconnect instead of instantly. Losing the ANSWER
        because the notification failed would be a far worse trade.
        """
        await self._redis.publish(channel_for(event.turn_id), event.encode())

    async def subscribe(
        self, turn_id: uuid.UUID, *, timeout_s: float = 1.0
    ) -> AsyncIterator[LiveEvent | None]:
        """Yield live events for one turn.

        Yields None on each idle timeout. That tick is what lets the caller emit
        an SSE heartbeat: without traffic, proxies and mobile networks close an
        idle connection well before a long turn finishes, and the client cannot
        tell that from the server having died.
        """
        pubsub = self._redis.pubsub()
        await pubsub.subscribe(channel_for(turn_id))
        try:
            while True:
                message = await pubsub.get_message(
                    ignore_subscribe_messages=True, timeout=timeout_s
                )
                if message is None:
                    yield None
                    continue
                yield LiveEvent.decode(message["data"])
        finally:
            await pubsub.unsubscribe(channel_for(turn_id))
            await pubsub.aclose()
