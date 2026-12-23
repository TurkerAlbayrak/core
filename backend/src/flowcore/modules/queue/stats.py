"""How full the streams are, for ``GET /api/v1/system/queues`` and scaling decisions.

Ages are measured with the Redis server's clock against the time in the message ids,
so they do not depend on the clock of the API process asking.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast

from redis.asyncio import Redis
from redis.exceptions import ResponseError


@dataclass(frozen=True, slots=True)
class GroupStats:
    name: str
    consumers: int
    pending: int  # read by a consumer, not acked yet
    waiting: int | None  # not read by any consumer yet; None if Redis cannot tell
    oldest_pending_age_ms: int | None
    oldest_waiting_age_ms: int | None


@dataclass(frozen=True, slots=True)
class StreamStats:
    stream: str
    length: int
    groups: Sequence[GroupStats]


@dataclass(frozen=True, slots=True)
class DelayedStats:
    key: str
    size: int
    next_due_in_ms: int | None  # negative when overdue


def _id_ms(entry_id: str) -> int:
    return int(entry_id.split("-", 1)[0])


async def _now_ms(redis: Redis) -> int:
    seconds, microseconds = await redis.time()
    return int(seconds) * 1000 + int(microseconds) // 1000


async def stream_stats(redis: Redis, stream: str) -> StreamStats:
    now = await _now_ms(redis)
    length = int(await redis.xlen(stream))
    try:
        groups: list[dict[str, Any]] = cast(Any, await redis.xinfo_groups(stream))
    except ResponseError:  # the stream does not exist yet
        groups = []
    result = []
    for group in groups:
        name = str(group["name"])
        summary: dict[str, Any] = cast(Any, await redis.xpending(stream, name))
        oldest_pending = summary.get("min")
        # The first entry after the last one handed out is the oldest one waiting.
        waiting_entries: list[tuple[str, Any]] = cast(
            Any, await redis.xrange(stream, f"({group['last-delivered-id']}", "+", count=1)
        )
        lag = group.get("lag")
        result.append(
            GroupStats(
                name=name,
                consumers=int(group["consumers"]),
                pending=int(group["pending"]),
                waiting=int(lag) if lag is not None else None,
                oldest_pending_age_ms=now - _id_ms(oldest_pending) if oldest_pending else None,
                oldest_waiting_age_ms=(
                    now - _id_ms(waiting_entries[0][0]) if waiting_entries else None
                ),
            )
        )
    return StreamStats(stream=stream, length=length, groups=result)


async def has_unread(redis: Redis, stream: str, group: str) -> bool:
    """Whether the stream holds messages no consumer of the group has read yet."""
    try:
        groups: list[dict[str, Any]] = cast(Any, await redis.xinfo_groups(stream))
    except ResponseError:  # the stream does not exist yet
        return False
    # Without its group (no consumer has started yet) every message is unread.
    last = next((entry["last-delivered-id"] for entry in groups if entry["name"] == group), None)
    start = "-" if last is None else f"({last}"
    return bool(await redis.xrange(stream, start, "+", count=1))


async def delayed_stats(redis: Redis, key: str) -> DelayedStats:
    now = await _now_ms(redis)
    size = int(await redis.zcard(key))
    first: list[tuple[str, float]] = cast(Any, await redis.zrange(key, 0, 0, withscores=True))
    return DelayedStats(
        key=key, size=size, next_due_in_ms=int(first[0][1]) - now if first else None
    )
