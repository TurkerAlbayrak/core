"""Redis Streams implementation of :class:`TaskQueue` (ADR-0002).

Each stream has consumer groups; a message read by one consumer of a group goes to no
other consumer of that group and stays in the group's pending list until acked.
"""

from typing import Any, cast

from redis.asyncio import Redis
from redis.exceptions import ResponseError

from flowcore.modules.queue.base import Delivery, Message

# Acked entries older than this are trimmed; the database, not the stream, is the
# record of what happened (05-worker-queue.md).
MAX_STREAM_LENGTH = 100_000


class RedisStreamsQueue:
    def __init__(self, redis: Redis, *, max_length: int = MAX_STREAM_LENGTH) -> None:
        # The client must use decode_responses=True and a socket timeout longer than
        # any block_ms passed to consume().
        self._redis = redis
        self._max_length = max_length

    async def ensure_group(self, stream: str, group: str) -> None:
        try:
            await self._redis.xgroup_create(stream, group, id="0", mkstream=True)
        except ResponseError as exc:
            if not str(exc).startswith("BUSYGROUP"):
                raise

    async def publish(self, stream: str, message: Message) -> str:
        fields: dict[Any, Any] = dict(message)  # redis-py's key type is invariant
        delivery_id = await self._redis.xadd(
            stream, fields, maxlen=self._max_length, approximate=True
        )
        return str(delivery_id)

    async def consume(
        self, stream: str, group: str, consumer: str, *, count: int, block_ms: int
    ) -> list[Delivery]:
        if count < 1 or block_ms < 1:
            # BLOCK 0 would wait forever and shutdown could never interrupt it.
            raise ValueError("count and block_ms must be positive")
        # With decode_responses=True: [[stream, [(id, {field: value})]]], or None.
        response: list[tuple[str, list[tuple[str, dict[str, str]]]]] | None = cast(
            Any,
            await self._redis.xreadgroup(
                group, consumer, {stream: ">"}, count=count, block=block_ms
            ),
        )
        return [
            Delivery(stream=name, id=delivery_id, message=fields)
            for name, entries in response or []
            for delivery_id, fields in entries
        ]

    async def ack(self, stream: str, group: str, delivery_id: str) -> None:
        await self._redis.xack(stream, group, delivery_id)
