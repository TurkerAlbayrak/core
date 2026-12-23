"""A leader lock in Redis: one of several scheduler processes does the work (05 §Scheduler).

``SET key owner NX PX ttl`` takes the lock; only its owner can renew or release it,
which a Lua script checks atomically. A leader that stops renewing (it died, or lost
Redis for longer than ``ttl_ms``) loses the lock and a standby takes over.
"""

from typing import Any, cast

from redis.asyncio import Redis

_RENEW = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('PEXPIRE', KEYS[1], ARGV[2])
end
return 0
"""
_RELEASE = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


class LeaderLock:
    def __init__(self, redis: Redis, key: str, owner: str, *, ttl_ms: int = 10_000) -> None:
        self._redis = redis
        self.key = key
        self.owner = owner
        self.ttl_ms = ttl_ms

    async def acquire_or_renew(self) -> bool:
        """``True`` if this owner holds the lock for another ``ttl_ms`` now."""
        renewed = await cast(Any, self._redis.eval(_RENEW, 1, self.key, self.owner, self.ttl_ms))
        if renewed:
            return True
        return bool(await self._redis.set(self.key, self.owner, nx=True, px=self.ttl_ms))

    async def release(self) -> None:
        """Give the lock up at once, so a standby need not wait for it to expire."""
        await cast(Any, self._redis.eval(_RELEASE, 1, self.key, self.owner))
