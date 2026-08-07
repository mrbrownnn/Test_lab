"""Turn queue: the seam between accepting work and doing it.

A turn is tens of seconds of sequential model calls. Serving that inside the HTTP
request is what created most of the operational problems in the previous design:
the request outlives proxy timeouts, a client that disconnects has already been
charged for work nobody will read, a rollout has to drain for longer than any
health check will tolerate, and there is no way to retry without the user
retyping.

Accepting the turn and answering it asynchronously fixes all four at once. The
gateway's job becomes short and cheap; the worker's job becomes independently
scalable, on queue depth rather than on request rate.

Two implementations behind one protocol: Pub/Sub for deployment, in-memory for
tests and local runs. The protocol is narrow on purpose — anything richer would
bake Pub/Sub's delivery semantics into the caller and make the AWS swap a rewrite
rather than a substitution.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass
from typing import Any, AsyncIterator, Optional, Protocol


@dataclass(frozen=True)
class TurnJob:
    """The message body. Deliberately just identifiers.

    The message carries no financial data and no message text — only the turn id.
    The worker re-reads everything it needs from the database, which means the
    queue is not a place where a user's profile can leak, be replayed, or go
    stale between publish and delivery.
    """

    turn_id: uuid.UUID
    user_id: uuid.UUID
    session_id: uuid.UUID
    request_id: str

    def encode(self) -> bytes:
        return json.dumps(
            {
                "turn_id": str(self.turn_id),
                "user_id": str(self.user_id),
                "session_id": str(self.session_id),
                "request_id": self.request_id,
            }
        ).encode()

    @classmethod
    def decode(cls, raw: bytes) -> TurnJob:
        data = json.loads(raw)
        return cls(
            turn_id=uuid.UUID(data["turn_id"]),
            user_id=uuid.UUID(data["user_id"]),
            session_id=uuid.UUID(data["session_id"]),
            request_id=data["request_id"],
        )


@dataclass
class Delivery:
    """One received message, with its acknowledgement handles.

    Attributes:
        job: The decoded job.
        attempt: Delivery attempt number, 1-based.
        ack: Mark as done. The message will not be redelivered.
        nack: Return it for redelivery.
    """

    job: TurnJob
    attempt: int
    ack: Any
    nack: Any


class TurnQueue(Protocol):
    async def publish(self, job: TurnJob) -> str: ...
    def subscribe(self, *, prefetch: int) -> AsyncIterator[Delivery]: ...
    async def close(self) -> None: ...


class MemoryQueue:
    """In-process queue for tests and single-process local development.

    Not a fallback for production. It has no persistence, no redelivery and no
    cross-process visibility — a worker crash loses the turn silently, which is
    precisely the failure the real queue exists to prevent. The
    ``queue_backend`` setting is validated so this cannot be selected outside
    local and test environments.
    """

    def __init__(self) -> None:
        self._queue: asyncio.Queue[TurnJob] = asyncio.Queue()
        self.published: list[TurnJob] = []

    async def publish(self, job: TurnJob) -> str:
        self.published.append(job)
        await self._queue.put(job)
        return str(job.turn_id)

    async def subscribe(self, *, prefetch: int = 1) -> AsyncIterator[Delivery]:
        while True:
            job = await self._queue.get()
            yield Delivery(
                job=job,
                attempt=1,
                ack=_noop,
                nack=lambda j=job: self._queue.put_nowait(j),
            )

    async def close(self) -> None:
        return None


async def _noop(*_args: Any, **_kwargs: Any) -> None:
    return None


class PubSubQueue:
    """Google Cloud Pub/Sub.

    Delivery is AT LEAST ONCE, which is not a caveat to work around but the
    contract to design to: the worker claims each turn with a conditional
    ``QUEUED → RUNNING`` update, so a duplicate delivery finds the row already
    claimed and acks without paying for a second set of model calls.

    Retry policy is split by failure class, because "retry everything" and "retry
    nothing" are both wrong here. A 429 from the provider should come back; an
    invalid API key should go to the dead-letter topic immediately rather than
    burning the redelivery budget discovering the same thing five times.
    """

    def __init__(
        self,
        *,
        project_id: str,
        topic: str,
        subscription: str,
        publisher: Optional[Any] = None,
        subscriber: Optional[Any] = None,
    ) -> None:
        from google.cloud import pubsub_v1  # imported lazily: tests never need it

        self._publisher = publisher or pubsub_v1.PublisherClient()
        self._subscriber = subscriber or pubsub_v1.SubscriberClient()
        self._topic_path = self._publisher.topic_path(project_id, topic)
        self._subscription_path = self._subscriber.subscription_path(
            project_id, subscription
        )

    async def publish(self, job: TurnJob) -> str:
        future = self._publisher.publish(
            self._topic_path,
            job.encode(),
            # Attributes are filterable server-side, so an incident can be
            # drained by user without decoding every message body.
            user_id=str(job.user_id),
            request_id=job.request_id,
        )
        return await asyncio.to_thread(future.result)

    async def subscribe(self, *, prefetch: int = 4) -> AsyncIterator[Delivery]:
        loop = asyncio.get_running_loop()
        inbox: asyncio.Queue[Delivery] = asyncio.Queue()

        def on_message(message: Any) -> None:
            delivery = Delivery(
                job=TurnJob.decode(message.data),
                attempt=int(message.delivery_attempt or 1),
                ack=message.ack,
                nack=message.nack,
            )
            loop.call_soon_threadsafe(inbox.put_nowait, delivery)

        from google.cloud import pubsub_v1

        handle = self._subscriber.subscribe(
            self._subscription_path,
            callback=on_message,
            # Flow control is the backpressure. Without it Pub/Sub delivers as
            # fast as it can and the worker holds hundreds of turns it has no
            # capacity to run, all of them ticking towards their deadlines.
            flow_control=pubsub_v1.types.FlowControl(max_messages=prefetch),
        )
        try:
            while True:
                yield await inbox.get()
        finally:
            handle.cancel()

    async def close(self) -> None:
        await asyncio.to_thread(self._subscriber.close)


def build_queue(cfg: Any) -> TurnQueue:
    """Construct the queue named in configuration."""
    if cfg.queue_backend == "memory":
        return MemoryQueue()  # type: ignore[return-value]
    return PubSubQueue(  # type: ignore[return-value]
        project_id=cfg.gcp_project_id,
        topic=cfg.pubsub_topic,
        subscription=cfg.pubsub_subscription,
    )
