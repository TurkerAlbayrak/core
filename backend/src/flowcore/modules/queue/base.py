"""The queue interface the engine depends on (05-worker-queue.md, ADR-0002).

Redis Streams is the only implementation; the interface exists so the engine never
talks to Redis directly. Messages are flat string maps, which every broker can carry.
Delivery is at-least-once (ADR-0003): a message stays pending until it is acked, so
consumers must tolerate seeing it twice.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

type Message = Mapping[str, str]


@dataclass(frozen=True, slots=True)
class Delivery:
    """One message handed to one consumer; ``id`` is what :meth:`TaskQueue.ack` takes."""

    stream: str
    id: str
    message: Message
    # How often the group has handed the message out. Above 1 it was taken over from a
    # consumer that stopped (or failed to handle it) before acking it.
    deliveries: int = 1


@dataclass(frozen=True, slots=True)
class Pending:
    """A message a consumer of the group has read but not acked yet."""

    id: str
    consumer: str
    idle_ms: int
    deliveries: int


class TaskQueue(Protocol):
    async def ensure_group(self, stream: str, group: str) -> None:
        """Create the consumer group (and the stream) if missing; safe to call repeatedly.

        A new group starts at the beginning of the stream, so messages published before
        any consumer started are not lost.
        """
        ...

    async def publish(self, stream: str, message: Message) -> str:
        """Append a message and return its id."""
        ...

    async def consume(
        self, stream: str, group: str, consumer: str, *, count: int, block_ms: int
    ) -> list[Delivery]:
        """Up to ``count`` messages no consumer of the group has seen; waits up to ``block_ms``.

        Returns an empty list when nothing arrived in time; ``block_ms=0`` does not wait.
        """
        ...

    async def ack(self, stream: str, group: str, delivery_id: str) -> None:
        """Mark a message as handled so it is never delivered again."""
        ...

    async def pending(
        self, stream: str, group: str, *, min_idle_ms: int, count: int, after: str | None = None
    ) -> list[Pending]:
        """Up to ``count`` unacked messages of the group, oldest first, idle ``min_idle_ms``+.

        ``after`` is the id of the last message of the previous page.
        """
        ...

    async def claim(
        self,
        stream: str,
        group: str,
        consumer: str,
        pending: Sequence[Pending],
        *,
        min_idle_ms: int,
    ) -> list[Delivery]:
        """Hand the ``pending`` messages over to ``consumer``.

        A message is only taken if it is still idle for ``min_idle_ms``: when two
        consumers claim the same message, the first one gets it. Messages that were
        trimmed from the stream meanwhile are dropped from the group, not returned.
        """
        ...

    async def schedule(
        self, delayed: str, stream: str, message: Message, *, delay_seconds: float
    ) -> None:
        """Keep ``message`` in the delayed set ``delayed`` until it is due for ``stream``.

        The message is not published by itself: :meth:`publish_due` moves it once
        ``delay_seconds`` have passed. Scheduling the same message to the same stream
        again only moves its due time.
        """
        ...

    async def publish_due(self, delayed: str, *, limit: int) -> int:
        """Publish up to ``limit`` due messages of ``delayed``; returns how many.

        Each message is removed and published in one step, so processes that call
        this at the same time never publish a message twice.
        """
        ...
