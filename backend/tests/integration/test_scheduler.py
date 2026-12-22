"""The leader lock and the scheduler against a real Redis."""

import asyncio
from collections.abc import Callable

import pytest
from redis.asyncio import Redis

from flowcore import scheduler as scheduler_module
from flowcore.config import Environment, Settings
from flowcore.modules.queue.redis_streams import RedisStreamsQueue
from flowcore.modules.scheduler import service
from flowcore.modules.scheduler.leader import LeaderLock
from flowcore.modules.scheduler.service import Job, Scheduler, publish_due

pytestmark = pytest.mark.integration


def lock(redis: Redis, key_prefix: str, owner: str, ttl_ms: int = 10_000) -> LeaderLock:
    return LeaderLock(redis, f"{key_prefix}:lock:scheduler", owner, ttl_ms=ttl_ms)


async def test_only_one_owner_holds_the_lock(redis: Redis, key_prefix: str) -> None:
    first, second = lock(redis, key_prefix, "a"), lock(redis, key_prefix, "b")

    assert await first.acquire_or_renew()
    assert not await second.acquire_or_renew()
    assert await first.acquire_or_renew()  # renewing

    await second.release()  # not the owner: nothing happens
    assert not await second.acquire_or_renew()
    await first.release()
    assert await second.acquire_or_renew()


async def test_a_lock_that_is_not_renewed_expires(redis: Redis, key_prefix: str) -> None:
    first = lock(redis, key_prefix, "a", ttl_ms=100)
    second = lock(redis, key_prefix, "b", ttl_ms=100)
    assert await first.acquire_or_renew()

    await asyncio.sleep(0.15)

    assert await second.acquire_or_renew()
    assert not await first.acquire_or_renew()


def counting_job(counts: dict[str, int], name: str) -> Job:
    async def run() -> None:
        counts[name] = counts.get(name, 0) + 1

    return Job(name, run, 0.01)


async def test_only_the_leader_runs_jobs_and_a_standby_takes_over(
    redis: Redis, key_prefix: str
) -> None:
    counts: dict[str, int] = {}
    leader = Scheduler(
        lock(redis, key_prefix, "a"), [counting_job(counts, "a")], renew_seconds=0.02
    )
    standby = Scheduler(
        lock(redis, key_prefix, "b"), [counting_job(counts, "b")], renew_seconds=0.02
    )
    running_leader = asyncio.create_task(leader.run())
    await asyncio.sleep(0.05)
    running_standby = asyncio.create_task(standby.run())
    await asyncio.sleep(0.1)

    assert counts.get("a", 0) > 0
    assert "b" not in counts
    assert (leader.is_leader, standby.is_leader) == (True, False)

    await leader.aclose()  # releases the lock: no need to wait for it to expire
    await running_leader
    await asyncio.sleep(0.1)

    assert counts.get("b", 0) > 0
    assert standby.is_leader
    await standby.aclose()
    await running_standby


async def test_a_failing_job_does_not_stop_the_others(redis: Redis, key_prefix: str) -> None:
    counts: dict[str, int] = {}

    async def broken() -> None:
        raise RuntimeError("boom")

    scheduler = Scheduler(
        lock(redis, key_prefix, "a"), [Job("broken", broken, 0.01), counting_job(counts, "ok")]
    )
    running = asyncio.create_task(scheduler.run())
    await asyncio.sleep(0.1)
    await scheduler.aclose()
    await running

    assert counts["ok"] > 1


async def test_without_redis_the_scheduler_does_no_work(redis: Redis, key_prefix: str) -> None:
    class Unreachable(LeaderLock):
        async def acquire_or_renew(self) -> bool:
            raise ConnectionError("redis is down")

    counts: dict[str, int] = {}
    scheduler = Scheduler(
        Unreachable(redis, f"{key_prefix}:lock", "a"), [counting_job(counts, "job")]
    )
    running = asyncio.create_task(scheduler.run())
    await asyncio.sleep(0.05)
    await scheduler.aclose()
    await running

    assert counts == {}


async def test_publish_due_moves_more_than_one_batch(
    redis: Redis, key_prefix: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "DUE_BATCH", 3)
    queue = RedisStreamsQueue(redis)
    delayed, stream = f"{key_prefix}:delayed", f"{key_prefix}:tasks"
    for n in range(7):
        await queue.schedule(delayed, stream, {"n": str(n)}, delay_seconds=0)

    assert await publish_due(queue, delayed) == 7
    assert await redis.xlen(stream) == 7


async def test_the_scheduler_process_moves_due_retries(
    redis: Redis, key_prefix: str, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scheduler_module, "DELAYED_INTERVAL_SECONDS", 0.01)
    settings = Settings(
        _env_file=None,
        environment=Environment.TEST,
        database_url=database_url,
        queue_prefix=key_prefix,
    )
    queue = RedisStreamsQueue(redis)
    stream = f"{key_prefix}:tasks:default"
    await queue.schedule(f"{key_prefix}:delayed", stream, {"n": "1"}, delay_seconds=0)
    stop = asyncio.Event()
    running = asyncio.create_task(scheduler_module.serve(settings, stop))

    await wait_for(lambda: redis.xlen(stream))
    stop.set()
    await asyncio.wait_for(running, timeout=5)

    assert not await redis.exists(f"{key_prefix}:lock:scheduler")  # released


async def wait_for(check: Callable[[], object]) -> None:
    for _ in range(250):
        result = check()
        if asyncio.iscoroutine(result) or isinstance(result, asyncio.Future):
            result = await result
        if result:
            return
        await asyncio.sleep(0.02)
    raise AssertionError("Condition not met within 5 s")
