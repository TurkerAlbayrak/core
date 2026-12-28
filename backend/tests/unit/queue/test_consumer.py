"""The consumer loop against an in-memory queue."""

import asyncio
from collections import deque
from collections.abc import Collection, Sequence

import pytest

from flowcore.modules.queue import consumer as consumer_module
from flowcore.modules.queue.base import Delivery, Message, Pending
from flowcore.modules.queue.consumer import Consumer, Recovery


class MemoryQueue:
    """A single-group queue; ``reads`` records the ``(stream, count)`` of every consume call."""

    def __init__(self, messages: list[Message] | None = None, *, stream: str = "s") -> None:
        self.waiting: dict[str, deque[Delivery]] = {}
        self._ids = 0
        for message in messages or []:
            self.add(stream, message)
        self.acked: list[str] = []
        self.reads: list[tuple[str, int]] = []
        self.groups: list[tuple[str, str]] = []
        self.pending_entries: dict[str, list[Pending]] = {}
        self.claims: list[tuple[str, list[str]]] = []
        self.fail_reads = 0
        self.fail_groups = 0

    def add(self, stream: str, message: Message) -> Delivery:
        delivery = Delivery(stream, str(self._ids), message)
        self._ids += 1
        self.waiting.setdefault(stream, deque()).append(delivery)
        return delivery

    async def ensure_group(self, stream: str, group: str) -> None:
        if self.fail_groups:
            self.fail_groups -= 1
            raise ConnectionError("redis is down")
        self.groups.append((stream, group))

    async def publish(self, stream: str, message: Message) -> str:
        return self.add(stream, message).id

    async def schedule(
        self, delayed: str, stream: str, message: Message, *, delay_seconds: float
    ) -> None:
        raise NotImplementedError

    async def publish_due(self, delayed: str, *, limit: int) -> int:
        raise NotImplementedError

    async def consume(
        self, stream: str, group: str, consumer: str, *, count: int, block_ms: int
    ) -> list[Delivery]:
        self.reads.append((stream, count))
        if self.fail_reads:
            self.fail_reads -= 1
            raise ConnectionError("redis is down")
        waiting = self.waiting.setdefault(stream, deque())
        taken = [waiting.popleft() for _ in range(min(count, len(waiting)))]
        if not taken:
            await asyncio.sleep(block_ms / 1000)
        return taken

    async def ack(self, stream: str, group: str, delivery_id: str) -> None:
        self.acked.append(delivery_id)

    async def pending(
        self, stream: str, group: str, *, min_idle_ms: int, count: int, after: str | None = None
    ) -> list[Pending]:
        entries = self.pending_entries.get(stream, [])
        if after is not None:
            entries = [entry for entry in entries if int(entry.id) > int(after)]
        return entries[:count]

    async def claim(
        self,
        stream: str,
        group: str,
        consumer: str,
        pending: Sequence[Pending],
        *,
        min_idle_ms: int,
    ) -> list[Delivery]:
        ids = [entry.id for entry in pending]
        self.claims.append((stream, ids))
        remaining = self.pending_entries.get(stream, [])
        self.pending_entries[stream] = [entry for entry in remaining if entry.id not in ids]
        return [
            Delivery(stream, entry.id, {"claimed": entry.id}, deliveries=entry.deliveries + 1)
            for entry in pending
        ]


def make(
    queue: MemoryQueue,
    handler: consumer_module.Handler,
    *,
    streams: Sequence[str] = ("s",),
    concurrency: int = 10,
    recovery: Recovery | None = None,
) -> Consumer:
    return Consumer(
        queue,
        handler,
        streams=streams,
        group="g",
        name="c",
        block_ms=5,
        concurrency=concurrency,
        recovery=recovery,
    )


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
    assert queue.reads == [("s", 2)]  # full: no further reads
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

    assert queue.reads == [("s", 10)]  # the read did return the message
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


def test_rejects_a_consumer_without_streams() -> None:
    with pytest.raises(ValueError, match="stream"):
        make(MemoryQueue(), lambda _: asyncio.sleep(0), streams=())


async def test_reads_the_first_stream_before_the_next_and_waits_only_on_the_last() -> None:
    queue = MemoryQueue()
    queue.add("low", {"n": "low"})
    queue.add("high", {"n": "high"})
    seen: list[str] = []
    done = asyncio.Event()

    async def handler(delivery: Delivery) -> None:
        seen.append(delivery.message["n"])
        if len(seen) == 2:
            done.set()

    await run_until(make(queue, handler, streams=("high", "low"), concurrency=1), done)

    assert seen == ["high", "low"]
    assert queue.reads[:3] == [("high", 1), ("high", 1), ("low", 1)]
    assert queue.groups[:2] == [("high", "g"), ("low", "g")]


async def test_every_tenth_read_starts_at_the_second_stream() -> None:
    queue = MemoryQueue()
    for n in range(20):
        queue.add("high", {"n": f"high-{n}"})
    queue.add("low", {"n": "low"})
    seen: list[str] = []
    done = asyncio.Event()

    async def handler(delivery: Delivery) -> None:
        seen.append(delivery.message["n"])
        if delivery.message["n"] == "low":
            done.set()

    await run_until(make(queue, handler, streams=("high", "low"), concurrency=1), done)

    assert seen.index("low") == consumer_module.FAIR_EVERY - 1  # not after all 20


async def test_recovery_claims_messages_of_stopped_consumers_and_its_own_leftovers() -> None:
    queue = MemoryQueue()
    queue.pending_entries["s"] = [
        Pending("1", "dead", idle_ms=60_000, deliveries=1),
        Pending("2", "alive", idle_ms=60_000, deliveries=1),
        Pending("3", "c", idle_ms=60_000, deliveries=2),  # this name, not being handled
    ]
    asked: list[set[str]] = []

    async def alive(consumers: Collection[str]) -> set[str]:
        asked.append(set(consumers))
        return {"alive"}

    seen: list[tuple[str, int]] = []
    done = asyncio.Event()

    async def handler(delivery: Delivery) -> None:
        seen.append((delivery.id, delivery.deliveries))
        if len(seen) == 2:
            done.set()

    await run_until(make(queue, handler, recovery=Recovery(alive, interval_seconds=60)), done)

    assert asked == [{"dead", "alive"}]  # once: the next pass is a minute away
    assert queue.claims == [("s", ["1", "3"])]
    assert sorted(seen) == [("1", 2), ("3", 3)]
    assert sorted(queue.acked) == ["1", "3"]


async def test_recovery_looks_past_messages_of_running_consumers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(consumer_module, "_PENDING_PAGE", 3)
    queue = MemoryQueue()
    queue.pending_entries["s"] = [
        *(Pending(str(n), "alive", idle_ms=60_000, deliveries=1) for n in range(7)),
        Pending("7", "dead", idle_ms=60_000, deliveries=1),
    ]

    async def alive(consumers: Collection[str]) -> set[str]:
        return {"alive"} & set(consumers)

    done = asyncio.Event()

    async def handler(delivery: Delivery) -> None:
        done.set()

    await run_until(make(queue, handler, recovery=Recovery(alive, interval_seconds=60)), done)

    assert queue.acked == ["7"]


async def test_recovery_leaves_messages_this_consumer_is_handling() -> None:
    queue = MemoryQueue([{"n": "slow"}])
    started = asyncio.Event()
    release = asyncio.Event()

    async def handler(delivery: Delivery) -> None:
        started.set()
        await release.wait()

    async def alive(consumers: Collection[str]) -> set[str]:
        return set()

    consumer = make(queue, handler, recovery=Recovery(alive, interval_seconds=0))
    loop = asyncio.create_task(consumer.run())
    await asyncio.wait_for(started.wait(), timeout=2)
    # The message being handled now shows up as this consumer's pending entry.
    queue.pending_entries["s"] = [Pending("0", "c", idle_ms=60_000, deliveries=1)]
    await asyncio.sleep(0.05)

    consumer.stop()
    await asyncio.wait_for(loop, timeout=1)
    release.set()
    await consumer.drain()
    assert queue.claims == [("s", [])] * len(queue.claims)  # passes ran, took nothing
    assert queue.claims


async def test_draining_right_after_the_last_message_ends() -> None:
    # Whoever the handler wakes up runs before the consumer has forgotten its task.
    handled = asyncio.Event()

    async def handler(delivery: Delivery) -> None:
        handled.set()

    queue = MemoryQueue()
    consumer = make(queue, handler)
    consumer._spawn(queue.add("s", {}))
    await handled.wait()

    await consumer.drain()  # used to spin forever without letting the loop run

    assert not consumer._running
