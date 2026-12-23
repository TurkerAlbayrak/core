"""The Redis Streams queue against a real Redis."""

import asyncio

import pytest
from redis.asyncio import Redis
from structlog.testing import capture_logs

from flowcore.modules.queue import consumer as consumer_module
from flowcore.modules.queue.base import Delivery
from flowcore.modules.queue.consumer import Consumer
from flowcore.modules.queue.redis_streams import RedisStreamsQueue

pytestmark = pytest.mark.integration


@pytest.fixture
def queue(redis: Redis) -> RedisStreamsQueue:
    return RedisStreamsQueue(redis)


async def test_messages_published_before_the_group_exists_are_delivered(
    queue: RedisStreamsQueue, key_prefix: str
) -> None:
    stream = f"{key_prefix}:tasks"
    message_id = await queue.publish(stream, {"kind": "task", "n": "1"})
    await queue.ensure_group(stream, "workers")
    await queue.ensure_group(stream, "workers")  # idempotent

    deliveries = await queue.consume(stream, "workers", "w1", count=10, block_ms=100)

    assert [(d.stream, d.id, d.message) for d in deliveries] == [
        (stream, message_id, {"kind": "task", "n": "1"})
    ]


async def test_consumers_of_one_group_share_the_messages(
    queue: RedisStreamsQueue, key_prefix: str
) -> None:
    stream = f"{key_prefix}:tasks"
    await queue.ensure_group(stream, "workers")
    for n in range(4):
        await queue.publish(stream, {"n": str(n)})

    first = await queue.consume(stream, "workers", "w1", count=3, block_ms=100)
    second = await queue.consume(stream, "workers", "w2", count=3, block_ms=100)

    assert [d.message["n"] for d in first] == ["0", "1", "2"]
    assert [d.message["n"] for d in second] == ["3"]
    assert await queue.consume(stream, "workers", "w1", count=3, block_ms=50) == []


async def test_ack_removes_the_message_from_the_pending_list(
    queue: RedisStreamsQueue, redis: Redis, key_prefix: str
) -> None:
    stream = f"{key_prefix}:tasks"
    await queue.ensure_group(stream, "workers")
    await queue.publish(stream, {"n": "1"})
    await queue.publish(stream, {"n": "2"})
    first, second = await queue.consume(stream, "workers", "w1", count=2, block_ms=100)

    await queue.ack(stream, "workers", first.id)

    pending = await redis.xpending_range(stream, "workers", min="-", max="+", count=10)
    assert [entry["message_id"] for entry in pending] == [second.id]


async def test_each_group_gets_every_message(queue: RedisStreamsQueue, key_prefix: str) -> None:
    stream = f"{key_prefix}:results"
    await queue.ensure_group(stream, "orchestrators")
    await queue.ensure_group(stream, "audit")
    await queue.publish(stream, {"n": "1"})

    for group in ("orchestrators", "audit"):
        deliveries = await queue.consume(stream, group, "c", count=1, block_ms=100)
        assert [d.message for d in deliveries] == [{"n": "1"}]


async def test_trimming_drops_unread_entries_and_warns(redis: Redis, key_prefix: str) -> None:
    queue = RedisStreamsQueue(redis, max_length=10)
    stream = f"{key_prefix}:tasks"
    await queue.ensure_group(stream, "workers")
    with capture_logs() as logs:
        for n in range(500):
            await queue.publish(stream, {"n": str(n)})

    # Approximate trimming removes whole internal nodes, so the length stays near the cap.
    assert await redis.xlen(stream) < 500
    deliveries = await queue.consume(stream, "workers", "w1", count=500, block_ms=100)
    assert deliveries[0].message["n"] != "0"  # trimmed although nobody had read it
    warnings = [log for log in logs if log["event"] == "stream_at_max_length"]
    assert len(warnings) == 1  # throttled
    assert warnings[0]["stream"] == stream


@pytest.mark.parametrize(("count", "block_ms"), [(0, 100), (1, 0)])
async def test_consume_rejects_a_non_positive_count_or_block(
    queue: RedisStreamsQueue, key_prefix: str, count: int, block_ms: int
) -> None:
    with pytest.raises(ValueError, match="positive"):
        await queue.consume(f"{key_prefix}:t", "g", "c", count=count, block_ms=block_ms)


@pytest.mark.parametrize("lost", ["group", "stream"])
async def test_a_consumer_recovers_when_redis_loses_its_group(
    queue: RedisStreamsQueue,
    redis: Redis,
    key_prefix: str,
    monkeypatch: pytest.MonkeyPatch,
    lost: str,
) -> None:
    monkeypatch.setattr(consumer_module, "RETRY_DELAY_SECONDS", 0.01)
    stream = f"{key_prefix}:tasks"
    handled: asyncio.Queue[str] = asyncio.Queue()

    async def handler(delivery: Delivery) -> None:
        handled.put_nowait(delivery.message["n"])

    consumer = Consumer(queue, handler, stream=stream, group="workers", name="w1", block_ms=20)
    running = asyncio.create_task(consumer.run())
    try:
        await queue.publish(stream, {"n": "before"})
        assert await asyncio.wait_for(handled.get(), timeout=2) == "before"

        if lost == "group":
            await redis.xgroup_destroy(stream, "workers")
            await redis.xtrim(stream, maxlen=0)
        else:
            await redis.delete(stream)
        await queue.publish(stream, {"n": "after"})

        assert await asyncio.wait_for(handled.get(), timeout=2) == "after"
    finally:
        consumer.stop()
        await running
        await consumer.drain()
