"""The Redis Streams queue against a real Redis."""

import asyncio
from typing import cast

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


@pytest.mark.parametrize(("count", "block_ms"), [(0, 100), (1, -1)])
async def test_consume_rejects_a_non_positive_count_or_a_negative_block(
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

    consumer = Consumer(queue, handler, streams=[stream], group="workers", name="w1", block_ms=20)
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


async def read_stream(redis: Redis, stream: str) -> list[tuple[str, dict[str, str]]]:
    return cast(list[tuple[str, dict[str, str]]], await redis.xrange(stream))


async def test_a_scheduled_message_is_published_once_it_is_due(
    queue: RedisStreamsQueue, redis: Redis, key_prefix: str
) -> None:
    delayed, stream = f"{key_prefix}:delayed", f"{key_prefix}:tasks"
    await queue.schedule(delayed, stream, {"node_id": "now"}, delay_seconds=0)
    await queue.schedule(delayed, stream, {"node_id": "later"}, delay_seconds=60)

    assert await queue.publish_due(delayed, limit=10) == 1

    entries = await read_stream(redis, stream)
    assert [fields for _, fields in entries] == [{"node_id": "now"}]
    assert await redis.zcard(delayed) == 1  # "later" keeps waiting


async def test_scheduling_the_same_message_again_keeps_one_copy(
    queue: RedisStreamsQueue, redis: Redis, key_prefix: str
) -> None:
    delayed, stream = f"{key_prefix}:delayed", f"{key_prefix}:tasks"
    message = {"execution_id": "e", "node_id": "n", "attempt": "2"}
    await queue.schedule(delayed, stream, message, delay_seconds=60)
    await queue.schedule(delayed, stream, dict(reversed(message.items())), delay_seconds=0)

    assert await queue.publish_due(delayed, limit=10) == 1
    assert await redis.zcard(delayed) == 0
    assert await redis.xlen(stream) == 1


async def test_concurrent_movers_publish_each_message_once(
    queue: RedisStreamsQueue, redis: Redis, key_prefix: str
) -> None:
    delayed, stream = f"{key_prefix}:delayed", f"{key_prefix}:tasks"
    for n in range(50):
        await queue.schedule(delayed, stream, {"n": str(n)}, delay_seconds=0)

    moved = await asyncio.gather(*(queue.publish_due(delayed, limit=7) for _ in range(10)))

    assert sum(moved) == 50
    entries = await read_stream(redis, stream)
    assert sorted(int(fields["n"]) for _, fields in entries) == list(range(50))


async def test_a_read_without_waiting_returns_at_once(
    queue: RedisStreamsQueue, key_prefix: str
) -> None:
    stream = f"{key_prefix}:tasks"
    await queue.ensure_group(stream, "workers")

    async with asyncio.timeout(1):
        assert await queue.consume(stream, "workers", "w1", count=1, block_ms=0) == []


async def test_pending_lists_unacked_messages_that_are_idle_long_enough(
    queue: RedisStreamsQueue, key_prefix: str
) -> None:
    stream = f"{key_prefix}:tasks"
    await queue.ensure_group(stream, "workers")
    await queue.publish(stream, {"n": "1"})
    await queue.publish(stream, {"n": "2"})
    first, second = await queue.consume(stream, "workers", "w1", count=2, block_ms=100)
    await queue.ack(stream, "workers", second.id)

    assert await queue.pending(stream, "workers", min_idle_ms=60_000, count=10) == []
    await asyncio.sleep(0.02)
    (entry,) = await queue.pending(stream, "workers", min_idle_ms=10, count=10)

    assert (entry.id, entry.consumer, entry.deliveries) == (first.id, "w1", 1)
    assert entry.idle_ms >= 10


async def test_claim_hands_a_message_to_another_consumer_once(
    queue: RedisStreamsQueue, key_prefix: str
) -> None:
    stream = f"{key_prefix}:tasks"
    await queue.ensure_group(stream, "workers")
    await queue.publish(stream, {"n": "1"})
    (read,) = await queue.consume(stream, "workers", "dead", count=1, block_ms=100)
    await asyncio.sleep(0.02)
    pending = await queue.pending(stream, "workers", min_idle_ms=10, count=10)

    claimed = await queue.claim(stream, "workers", "w2", pending, min_idle_ms=10)
    # The claim made the message busy again, so a second claimer gets nothing.
    again = await queue.claim(stream, "workers", "w3", pending, min_idle_ms=10)

    assert [(d.id, d.message, d.deliveries) for d in claimed] == [(read.id, {"n": "1"}, 2)]
    assert again == []
    (entry,) = await queue.pending(stream, "workers", min_idle_ms=0, count=10)
    assert entry.consumer == "w2"


async def test_claim_drops_messages_trimmed_from_the_stream(
    queue: RedisStreamsQueue, redis: Redis, key_prefix: str
) -> None:
    stream = f"{key_prefix}:tasks"
    await queue.ensure_group(stream, "workers")
    await queue.publish(stream, {"n": "1"})
    (read,) = await queue.consume(stream, "workers", "dead", count=1, block_ms=100)
    await redis.xdel(stream, read.id)
    pending = await queue.pending(stream, "workers", min_idle_ms=0, count=10)

    assert await queue.claim(stream, "workers", "w2", pending, min_idle_ms=0) == []
    assert await redis.xlen(stream) == 0


async def test_pending_messages_are_read_page_by_page(
    queue: RedisStreamsQueue, key_prefix: str
) -> None:
    stream = f"{key_prefix}:tasks"
    await queue.ensure_group(stream, "workers")
    ids = [await queue.publish(stream, {"n": str(n)}) for n in range(5)]
    await queue.consume(stream, "workers", "w1", count=5, block_ms=100)

    first = await queue.pending(stream, "workers", min_idle_ms=0, count=3)
    rest = await queue.pending(stream, "workers", min_idle_ms=0, count=3, after=first[-1].id)

    assert [entry.id for entry in first] == ids[:3]
    assert [entry.id for entry in rest] == ids[3:]
