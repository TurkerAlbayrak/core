"""Redis Streams implementation of :class:`TaskQueue` (ADR-0002).

Each stream has consumer groups; a message read by one consumer of a group goes to no
other consumer of that group and stays in the group's pending list until acked.
"""

import time
from typing import Any, cast

from redis.asyncio import Redis
from redis.exceptions import ResponseError

from flowcore.core.logging import get_logger
from flowcore.modules.queue.base import Delivery, Message

logger = get_logger(__name__)

# Beyond this length XADD trims the oldest entries whether or not any group has read
# or acked them, so a backlog this deep loses messages. The cap only bounds Redis
# memory; it is set far above any expected backlog, and reaching it is logged.
MAX_STREAM_LENGTH = 100_000
# At the cap nearly every publish would warn; one line per stream per interval is enough.
_FULL_WARNING_INTERVAL_SECONDS = 60.0


class RedisStreamsQueue:
    def __init__(self, redis: Redis, *, max_length: int = MAX_STREAM_LENGTH) -> None:
        # The client must use decode_responses=True and a socket timeout longer than
        # any block_ms passed to consume().
        self._redis = redis
        self._max_length = max_length
        self._last_full_warning: dict[str, float] = {}

    async def ensure_group(self, stream: str, group: str) -> None:
        try:
            await self._redis.xgroup_create(stream, group, id="0", mkstream=True)
        except ResponseError as exc:
            if not str(exc).startswith("BUSYGROUP"):
                raise

    async def publish(self, stream: str, message: Message) -> str:
        fields: dict[Any, Any] = dict(message)  # redis-py's key type is invariant
        async with self._redis.pipeline(transaction=False) as pipe:
            pipe.xadd(stream, fields, maxlen=self._max_length, approximate=True)
            pipe.xlen(stream)
            delivery_id, length = await pipe.execute()
        if length >= self._max_length:
            self._warn_full(stream, length)
        return str(delivery_id)

    def _warn_full(self, stream: str, length: int) -> None:
        now = time.monotonic()
        last = self._last_full_warning.get(stream)
        if last is not None and now - last < _FULL_WARNING_INTERVAL_SECONDS:
            return
        self._last_full_warning[stream] = now
        logger.warning(
            "stream_at_max_length",
            stream=stream,
            length=length,
            max_length=self._max_length,
            detail="the oldest entries are trimmed even if no consumer has read them",
        )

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
