"""Heartbeats and the worker registry against a real Redis."""

import asyncio
from collections.abc import Mapping

import pytest
from redis.asyncio import Redis

from flowcore.modules.queue.registry import Heartbeat, WorkerRegistry

pytestmark = pytest.mark.integration


@pytest.fixture
def registry(redis: Redis, key_prefix: str) -> WorkerRegistry:
    return WorkerRegistry(redis, prefix=key_prefix, ttl_seconds=0.2)


async def test_a_worker_is_alive_while_it_beats(registry: WorkerRegistry) -> None:
    await registry.beat("w1", {"role": "worker", "in_flight": "2"})
    await registry.beat("w2", {"role": "worker"})

    assert await registry.alive(["w1", "w2", "w3"]) == {"w1", "w2"}
    assert await registry.alive([]) == set()
    listed = {state.id: state for state in await registry.list()}
    assert listed["w1"].online
    assert listed["w1"].info == {"role": "worker", "in_flight": "2"}


async def test_a_worker_whose_heartbeat_expired_is_listed_offline(
    registry: WorkerRegistry,
) -> None:
    await registry.beat("w1", {"role": "worker"})

    await asyncio.sleep(0.3)

    assert await registry.alive(["w1"]) == set()
    (state,) = await registry.list()
    assert (state.id, state.online, dict(state.info)) == ("w1", False, {})


async def test_a_beat_replaces_the_previous_details(registry: WorkerRegistry) -> None:
    await registry.beat("w1", {"memory_bytes": "1", "cpu_percent": "3"})
    await registry.beat("w1", {"cpu_percent": "4"})

    (state,) = await registry.list()
    assert state.info == {"cpu_percent": "4"}


async def test_removing_a_worker_forgets_it(registry: WorkerRegistry) -> None:
    await registry.beat("w1", {})
    await registry.remove("w1")

    assert await registry.list() == []
    assert await registry.alive(["w1"]) == set()


async def test_the_list_is_empty_without_workers(registry: WorkerRegistry) -> None:
    assert await registry.list() == []


async def test_heartbeat_keeps_beating_until_stopped(registry: WorkerRegistry) -> None:
    beats = 0

    def info() -> dict[str, str]:
        nonlocal beats
        beats += 1
        return {"beat": str(beats)}

    heartbeat = Heartbeat(registry, "w1", info, interval_seconds=0.05)
    running = asyncio.create_task(heartbeat.run())
    await asyncio.sleep(0.3)  # longer than the TTL: only repeated beats keep it alive

    assert await registry.alive(["w1"]) == {"w1"}
    assert beats >= 3
    await heartbeat.stop()
    await asyncio.wait_for(running, timeout=1)
    assert await registry.list() == []


async def test_heartbeat_survives_a_failing_redis(redis: Redis) -> None:
    class Broken(WorkerRegistry):
        async def beat(self, worker_id: str, info: Mapping[str, str]) -> None:
            raise ConnectionError("redis is down")

        async def remove(self, worker_id: str) -> None:
            raise ConnectionError("redis is down")

    broken = Broken(redis)
    heartbeat = Heartbeat(broken, "w1", dict, interval_seconds=0.01)
    running = asyncio.create_task(heartbeat.run())
    await asyncio.sleep(0.05)

    await heartbeat.stop()
    await asyncio.wait_for(running, timeout=1)
