"""The consumer loop against an in-memory queue."""

import asyncio
from collections import deque

import pytest

from flowcore.modules.queue import consumer as consumer_module
from flowcore.modules.queue.base import Delivery, Message
from flowcore.modules.queue.consumer import Consumer


class MemoryQueue:
    """A single-group queue; ``reads`` records the ``count`` of every consume call."""

    def __init__(self, messages: list[Message] | None = None) -> None:
        self.waiting: deque[Delivery] = deque(
            Delivery("s", str(i), m) for i, m in enumerate(messages or [])
        )
        self.acked: list[str] = []
        self.reads: list[int] = []
        self.groups: list[tuple[str, str]] = []
        self.fail_reads = 0
        self.fail_groups = 0

    async def ensure_group(self, stream: str, group: str) -> None:
        if self.fail_groups:
            self.fail_groups -= 1
            raise ConnectionError("redis is down")
        self.groups.append((stream, group))

    async def publish(self, stream: str, message: Message) -> str:
        delivery = Delivery(stream, str(len(self.waiting) + len(self.acked)), message)
        self.waiting.append(delivery)
        return delivery.id

    async def schedule(
        self, delayed: str, stream: str, message: Message, *, delay_seconds: float
    ) -> None:
        raise NotImplementedError

    async def publish_due(self, delayed: str, *, limit: int) -> int:
        raise NotImplementedError

    async def consume(
        self, stream: str, group: str, consumer: str, *, count: int, block_ms: int
    ) -> list[Delivery]:
        self.reads.append(count)
        if self.fail_reads:
            self.fail_reads -= 1
            raise ConnectionError("redis is down")
        taken = [self.waiting.popleft() for _ in range(min(count, len(self.waiting)))]
        if not taken:
            await asyncio.sleep(block_ms / 1000)
        return taken

    async def ack(self, stream: str, group: str, delivery_id: str) -> None:
        self.acked.append(delivery_id)


def make(queue: MemoryQueue, handler: consumer_module.Handler, **kwargs: int) -> Consumer:
    return Consumer(queue, handler, stream="s", group="g", name="c", block_ms=5, **kwargs)


async def run_until(consumer: Consumer, done: asyncio.Event) -> None:
    loop = asyncio.create_task(consumer.run())
    await asyncio.wait_for(done.wait(), timeout=2)
    consumer.stop()
    await asyncio.wait_for(loop, timeout=1)
    await consumer.drain()


async def test_handles_every_message_and_acks_it() -> None:
    queue = MemoryQueue([{"n": "1"}, {"n": "2"}, {"n": "3"}])
    seen: list[str] = []
    done = asyncio.Event()

    async def handler(delivery: Delivery) -> None:
        seen.append(delivery.message["n"])
        if len(seen) == 3:
            done.set()

    await run_until(make(queue, handler), done)

    assert sorted(seen) == ["1", "2", "3"]
    assert sorted(queue.acked) == ["0", "1", "2"]
    assert queue.groups == [("s", "g")]


async def test_a_failing_handler_leaves_the_message_unacked() -> None:
    queue = MemoryQueue([{"n": "bad"}, {"n": "good"}])
    done = asyncio.Event()

    async def handler(delivery: Delivery) -> None:
        if delivery.message["n"] == "bad":
            raise RuntimeError("boom")
        done.set()

    await run_until(make(queue, handler), done)

    assert queue.acked == ["1"]


async def test_reads_only_as_many_messages_as_there_are_free_slots() -> None:
    queue = MemoryQueue([{"n": str(i)} for i in range(5)])
    release = asyncio.Event()
    started = 0
    done = asyncio.Event()

    async def handler(delivery: Delivery) -> None:
        nonlocal started
        started += 1
        if started == 2:
            done.set()
        await release.wait()

    consumer = make(queue, handler, concurrency=2)
    loop = asyncio.create_task(consumer.run())
    await asyncio.wait_for(done.wait(), timeout=2)
    await asyncio.sleep(0.02)  # the loop is now waiting for a free slot

    assert consumer.in_flight == 2
    assert queue.reads == [2]  # full: no further reads
    consumer.stop()
    await asyncio.wait_for(loop, timeout=1)
    release.set()
    await consumer.drain()
    assert len(queue.acked) == 2  # the other three were never read


async def test_keeps_reading_after_the_queue_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(consumer_module, "RETRY_DELAY_SECONDS", 0.01)
    queue = MemoryQueue([{"n": "1"}])
    queue.fail_reads = 2
    done = asyncio.Event()

    async def handler(delivery: Delivery) -> None:
        done.set()

    await run_until(make(queue, handler), done)

    assert queue.acked == ["0"]
    assert len(queue.reads) >= 3


async def test_keeps_trying_to_create_the_group(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(consumer_module, "RETRY_DELAY_SECONDS", 0.01)
    queue = MemoryQueue([{"n": "1"}])
    queue.fail_groups = 2
    done = asyncio.Event()

    async def handler(delivery: Delivery) -> None:
        done.set()

    await run_until(make(queue, handler), done)

    assert queue.groups == [("s", "g")]
    assert queue.acked == ["0"]


async def test_a_message_that_arrives_after_stop_is_not_handled() -> None:
    handled: list[str] = []

    class SlowQueue(MemoryQueue):
        reading = asyncio.Event()
        published = asyncio.Event()

        async def consume(
            self, stream: str, group: str, consumer: str, *, count: int, block_ms: int
        ) -> list[Delivery]:
            self.reading.set()
            await self.published.wait()
            return await super().consume(stream, group, consumer, count=count, block_ms=block_ms)

    queue = SlowQueue()

    async def handler(delivery: Delivery) -> None:
        handled.append(delivery.id)

    consumer = make(queue, handler)
    loop = asyncio.create_task(consumer.run())
    await asyncio.wait_for(queue.reading.wait(), timeout=2)
    consumer.stop()
    await consumer.drain()  # nothing runs: the caller now closes Redis and the database

    await queue.publish("s", {"n": "1"})
    queue.published.set()
    await asyncio.wait_for(loop, timeout=1)
    await consumer.drain()

    assert queue.reads == [10]  # the read did return the message
    assert handled == []
    assert queue.acked == []  # pending, for recovery to deliver again


async def test_stop_interrupts_the_wait_after_a_failed_read() -> None:
    queue = MemoryQueue()
    queue.fail_reads = 1

    async def handler(delivery: Delivery) -> None:  # pragma: no cover - nothing to read
        raise AssertionError

    consumer = make(queue, handler)
    loop = asyncio.create_task(consumer.run())
    for _ in range(100):
        if queue.reads:
            break
        await asyncio.sleep(0)
    consumer.stop()
    await asyncio.wait_for(loop, timeout=0.5)  # well before RETRY_DELAY_SECONDS


def test_rejects_a_concurrency_below_one() -> None:
    with pytest.raises(ValueError, match="concurrency"):
        make(MemoryQueue(), lambda _: asyncio.sleep(0), concurrency=0)
