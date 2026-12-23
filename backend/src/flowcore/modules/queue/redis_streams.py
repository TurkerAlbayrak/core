"""Redis Streams implementation of :class:`TaskQueue` (ADR-0002).

Each stream has consumer groups; a message read by one consumer of a group goes to no
other consumer of that group and stays in the group's pending list until acked.
"""

import json
import time
from collections.abc import Sequence
from typing import Any, cast

from redis.asyncio import Redis
from redis.exceptions import ResponseError

from flowcore.core.logging import get_logger
from flowcore.modules.queue.base import Delivery, Message, Pending

logger = get_logger(__name__)

# Beyond this length XADD trims the oldest entries whether or not any group has read
# or acked them, so a backlog this deep loses messages. The cap only bounds Redis
# memory; it is set far above any expected backlog, and reaching it is logged.
MAX_STREAM_LENGTH = 100_000
# At the cap nearly every publish would warn; one line per stream per interval is enough.
_FULL_WARNING_INTERVAL_SECONDS = 60.0

# Delayed messages live in a sorted set scored by their due time in epoch milliseconds;
# a member is the JSON of the target stream and the message. Both scripts read the
# clock of the Redis server, so processes with skewed clocks agree on what is due.
_SCHEDULE = """
local now = redis.call('TIME')
local now_ms = tonumber(now[1]) * 1000 + math.floor(tonumber(now[2]) / 1000)
redis.call('ZADD', KEYS[1], now_ms + tonumber(ARGV[1]), ARGV[2])
"""
# Removing and publishing in one script means a message cannot be published twice
# by two movers, nor lost between the two steps.
_PUBLISH_DUE = """
local now = redis.call('TIME')
local now_ms = tonumber(now[1]) * 1000 + math.floor(tonumber(now[2]) / 1000)
local due = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', now_ms, 'LIMIT', 0, ARGV[1])
for _, member in ipairs(due) do
    redis.call('ZREM', KEYS[1], member)
    local entry = cjson.decode(member)
    local fields = {}
    for name, value in pairs(entry.message) do
        fields[#fields + 1] = name
        fields[#fields + 1] = value
    end
    redis.call('XADD', entry.stream, 'MAXLEN', '~', ARGV[2], '*', unpack(fields))
end
return #due
"""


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
        if count < 1 or block_ms < 0:
            raise ValueError("count must be positive and block_ms not negative")
        # BLOCK 0 would wait forever, so no wait at all means sending no BLOCK.
        # With decode_responses=True: [[stream, [(id, {field: value})]]], or None.
        response: list[tuple[str, list[tuple[str, dict[str, str]]]]] | None = cast(
            Any,
            await self._redis.xreadgroup(
                group, consumer, {stream: ">"}, count=count, block=block_ms or None
            ),
        )
        return [
            Delivery(stream=name, id=delivery_id, message=fields)
            for name, entries in response or []
            for delivery_id, fields in entries
        ]

    async def ack(self, stream: str, group: str, delivery_id: str) -> None:
        await self._redis.xack(stream, group, delivery_id)

    async def pending(
        self, stream: str, group: str, *, min_idle_ms: int, count: int, after: str | None = None
    ) -> list[Pending]:
        rows: list[dict[str, Any]] = await self._redis.xpending_range(
            stream,
            group,
            min="-" if after is None else f"({after}",
            max="+",
            count=count,
            idle=min_idle_ms,
        )
        return [
            Pending(
                id=row["message_id"],
                consumer=row["consumer"],
                idle_ms=row["time_since_delivered"],
                deliveries=row["times_delivered"],
            )
            for row in rows
        ]

    async def claim(
        self,
        stream: str,
        group: str,
        consumer: str,
        pending: Sequence[Pending],
        *,
        min_idle_ms: int,
    ) -> list[Delivery]:
        if not pending:
            return []
        # XCLAIM counts the hand-over as one more delivery.
        deliveries = {entry.id: entry.deliveries + 1 for entry in pending}
        entries: list[tuple[str, dict[str, str] | None]] = cast(
            Any, await self._redis.xclaim(stream, group, consumer, min_idle_ms, list(deliveries))
        )
        return [
            Delivery(stream=stream, id=entry_id, message=fields, deliveries=deliveries[entry_id])
            for entry_id, fields in entries
            if fields is not None  # trimmed from the stream (Redis < 7 still returns it)
        ]

    async def schedule(
        self, delayed: str, stream: str, message: Message, *, delay_seconds: float
    ) -> None:
        # Sorted keys make the same message the same member, so it is kept only once.
        member = json.dumps({"stream": stream, "message": dict(message)}, sort_keys=True)
        delay_ms = max(0, round(delay_seconds * 1000))
        await cast(Any, self._redis.eval(_SCHEDULE, 1, delayed, delay_ms, member))

    async def publish_due(self, delayed: str, *, limit: int) -> int:
        # The target streams are not declared as keys: fine on one Redis server, which
        # is what FlowCore runs on, but not in Redis Cluster.
        published = await cast(
            Any, self._redis.eval(_PUBLISH_DUE, 1, delayed, limit, self._max_length)
        )
        return int(published)
