"""Which queue consumers are running: heartbeats in Redis (05 §Worker yaşam döngüsü).

Every worker and orchestrator process beats every few seconds: it writes its details
to ``{prefix}:worker:{id}``, a hash that expires after ``ttl_seconds``, and its last
beat to the ``{prefix}:workers`` sorted set. A process whose hash expired is offline:
recovery takes its pending messages over and ``GET /system/workers`` lists it as such
until it has been gone for :data:`FORGET_AFTER_SECONDS`.
"""

import asyncio
import contextlib
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

from redis.asyncio import Redis

from flowcore.core.logging import get_logger

logger = get_logger(__name__)

HEARTBEAT_INTERVAL_SECONDS = 5.0
HEARTBEAT_TTL_SECONDS = 15.0
FORGET_AFTER_SECONDS = 24 * 60 * 60


@dataclass(frozen=True, slots=True)
class WorkerState:
    id: str
    online: bool
    last_seen: datetime
    info: Mapping[str, str]


class WorkerRegistry:
    def __init__(
        self, redis: Redis, *, prefix: str = "fc", ttl_seconds: float = HEARTBEAT_TTL_SECONDS
    ) -> None:
        self._redis = redis
        self._prefix = prefix
        self.ttl_seconds = ttl_seconds

    @property
    def _members(self) -> str:
        return f"{self._prefix}:workers"

    def _key(self, worker_id: str) -> str:
        return f"{self._prefix}:worker:{worker_id}"

    async def beat(self, worker_id: str, info: Mapping[str, str]) -> None:
        now_ms = int(time.time() * 1000)
        key = self._key(worker_id)
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.delete(key)  # fields that are no longer reported go away
            fields: dict[Any, Any] = {**info, "last_seen_ms": str(now_ms)}
            pipe.hset(key, mapping=fields)
            pipe.pexpire(key, int(self.ttl_seconds * 1000))
            pipe.zadd(self._members, {worker_id: now_ms})
            pipe.zremrangebyscore(self._members, "-inf", now_ms - FORGET_AFTER_SECONDS * 1000)
            await pipe.execute()

    async def remove(self, worker_id: str) -> None:
        """Unregister on a clean shutdown; messages it left pending are free to take over."""
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.delete(self._key(worker_id))
            pipe.zrem(self._members, worker_id)
            await pipe.execute()

    async def alive(self, worker_ids: Collection[str]) -> set[str]:
        ids = list(worker_ids)
        if not ids:
            return set()
        async with self._redis.pipeline(transaction=False) as pipe:
            for worker_id in ids:
                pipe.exists(self._key(worker_id))
            found = await pipe.execute()
        return {worker_id for worker_id, exists in zip(ids, found, strict=True) if exists}

    async def list(self) -> list[WorkerState]:
        """Every process seen in the last day, most recently seen first."""
        members: list[tuple[str, float]] = cast(
            Any, await self._redis.zrange(self._members, 0, -1, desc=True, withscores=True)
        )
        if not members:
            return []
        async with self._redis.pipeline(transaction=False) as pipe:
            for worker_id, _ in members:
                pipe.hgetall(self._key(worker_id))
            details: list[dict[str, str]] = await pipe.execute()
        return [
            WorkerState(
                id=worker_id,
                online=bool(info),
                last_seen=datetime.fromtimestamp(score / 1000, UTC),
                info={k: v for k, v in info.items() if k != "last_seen_ms"},
            )
            for (worker_id, score), info in zip(members, details, strict=True)
        ]


class Heartbeat:
    """Beats for one process until :meth:`stop`; ``info`` is read before every beat."""

    def __init__(
        self,
        registry: WorkerRegistry,
        worker_id: str,
        info: Callable[[], Mapping[str, str]],
        *,
        interval_seconds: float = HEARTBEAT_INTERVAL_SECONDS,
    ) -> None:
        self.registry = registry
        self.worker_id = worker_id
        self._info = info
        self._interval = interval_seconds
        self._stopping = asyncio.Event()
        self._lock = asyncio.Lock()  # a beat in progress must not outlive stop()

    async def run(self) -> None:
        while not self._stopping.is_set():
            try:
                async with self._lock:
                    if self._stopping.is_set():
                        break
                    await self.registry.beat(self.worker_id, self._info())
            except Exception:
                # Redis is down: others will see this process as offline meanwhile.
                logger.exception("heartbeat_failed", worker_id=self.worker_id)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stopping.wait(), self._interval)

    async def stop(self) -> None:
        """Stop beating and unregister."""
        self._stopping.set()
        try:
            async with self._lock:
                await self.registry.remove(self.worker_id)
        except Exception:
            logger.exception("heartbeat_remove_failed", worker_id=self.worker_id)
