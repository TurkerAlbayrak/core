"""Live events over Redis Pub/Sub: the engine publishes, every API process listens (02 §4).

Delivery is best effort. An event says that something changed; the database says what is
true now. Events may be lost or arrive out of order, so a client that receives one reads
the state again instead of building it up from events.
"""

import asyncio
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime

from pydantic import BaseModel, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from flowcore.core.logging import get_logger

logger = get_logger(__name__)

# While Redis is down every publish would wait for its timeout and slow the engine down.
PUBLISH_PAUSE_SECONDS = 5.0
RECONNECT_SECONDS = 1.0
SUBSCRIPTION_BUFFER = 256

RESYNC = '{"type":"resync"}'


class LiveEvent(BaseModel):
    """``execution.<status>``, or ``node.<status>`` with the node and its attempt."""

    type: str
    execution_id: uuid.UUID
    workflow_id: uuid.UUID
    node_id: str | None = None
    attempt: int | None = None
    at: datetime


def _channel(prefix: str, workspace: uuid.UUID | str) -> str:
    return f"{prefix}:events:{workspace}"


class EventPublisher:
    def __init__(self, redis: Redis, *, prefix: str) -> None:
        self._redis = redis
        self._prefix = prefix
        self._paused_until = 0.0

    async def publish(self, workspace_id: uuid.UUID, events: Sequence[LiveEvent]) -> None:
        """Announce events; never raises because of Redis, since executions do not need it."""
        if not events or time.monotonic() < self._paused_until:
            return
        channel = _channel(self._prefix, workspace_id)
        try:
            async with self._redis.pipeline(transaction=False) as pipeline:
                for event in events:
                    pipeline.publish(channel, event.model_dump_json(exclude_none=True))
                await pipeline.execute()
        except (RedisError, OSError) as exc:
            self._paused_until = time.monotonic() + PUBLISH_PAUSE_SECONDS
            logger.warning("live_events_not_published", error=type(exc).__name__)


class Subscription:
    """The events of one workspace, or of one execution in it, waiting to be sent."""

    def __init__(self) -> None:
        self.execution_id: uuid.UUID | None = None
        self._messages: asyncio.Queue[str] = asyncio.Queue(SUBSCRIPTION_BUFFER)

    async def next(self) -> str:
        return await self._messages.get()

    def offer(self, message: str) -> None:
        """Buffer a message. A reader too slow to keep up is told to read the state again."""
        if self._messages.full():
            while not self._messages.empty():
                self._messages.get_nowait()
            message = RESYNC
        self._messages.put_nowait(message)


class EventHub:
    """Hands the events of all workspaces to the subscriptions of this process.

    One Redis connection serves every client. Whenever it is (re)established, clients get
    a ``resync`` message, because events published in between are gone.
    """

    def __init__(self, redis: Redis, *, prefix: str) -> None:
        self._redis = redis
        self._prefix = prefix
        self._subscriptions: dict[uuid.UUID, set[Subscription]] = {}
        self.listening = asyncio.Event()  # set while events arrive from Redis

    @contextmanager
    def subscribe(self, workspace_id: uuid.UUID) -> Iterator[Subscription]:
        subscription = Subscription()
        group = self._subscriptions.setdefault(workspace_id, set())
        group.add(subscription)
        try:
            yield subscription
        finally:
            group.discard(subscription)
            if not group and self._subscriptions.get(workspace_id) is group:
                del self._subscriptions[workspace_id]

    async def run(self) -> None:
        """Listen until cancelled."""
        failing = False
        while True:
            try:
                async with self._redis.pubsub() as pubsub:
                    await pubsub.psubscribe(_channel(self._prefix, "*"))
                    while True:
                        message = await pubsub.get_message(timeout=1.0)
                        if message is None:
                            continue
                        if message["type"] == "psubscribe":
                            failing = False
                            self.listening.set()
                            self._resync()
                        elif message["type"] == "pmessage":
                            self._deliver(message["channel"], message["data"])
            except (RedisError, OSError) as exc:
                self.listening.clear()
                if not failing:
                    logger.warning("live_events_disconnected", error=type(exc).__name__)
                failing = True
                await asyncio.sleep(RECONNECT_SECONDS)

    def _resync(self) -> None:
        for group in self._subscriptions.values():
            for subscription in group:
                subscription.offer(RESYNC)

    def _deliver(self, channel: str, data: str) -> None:
        try:
            workspace_id = uuid.UUID(channel.removeprefix(_channel(self._prefix, "")))
            event = LiveEvent.model_validate_json(data)
        except (ValueError, ValidationError):
            logger.warning("live_event_malformed", channel=channel)
            return
        for subscription in self._subscriptions.get(workspace_id, ()):
            if subscription.execution_id in (None, event.execution_id):
                subscription.offer(data)
