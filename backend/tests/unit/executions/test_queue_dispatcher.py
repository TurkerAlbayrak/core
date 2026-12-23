"""How the queue dispatcher reacts when the orchestrator fails, with stand-ins for both."""

import asyncio
import time
import uuid
from collections import defaultdict, deque
from collections.abc import Sequence
from typing import Any, cast

from flowcore.modules.executions import messages
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.queue_dispatcher import QueueDispatcher
from flowcore.modules.executions.tasks import Task, TaskOutcome
from flowcore.modules.queue.base import Delivery, Message, Pending

EXECUTION = uuid.uuid4()


class StreamsInMemory:
    """Every stream has one group; ``acked`` lists ``(stream, id)``."""

    def __init__(self) -> None:
        self.waiting: defaultdict[str, deque[Delivery]] = defaultdict(deque)
        self.published: defaultdict[str, list[Message]] = defaultdict(list)
        self.acked: list[tuple[str, str]] = []
        # Per delayed set: (due time, stream, message).
        self.delayed: defaultdict[str, list[tuple[float, str, Message]]] = defaultdict(list)

    async def ensure_group(self, stream: str, group: str) -> None:
        pass

    async def publish(self, stream: str, message: Message) -> str:
        delivery_id = str(len(self.published[stream]))
        self.published[stream].append(message)
        self.waiting[stream].append(Delivery(stream, delivery_id, message))
        return delivery_id

    async def consume(
        self, stream: str, group: str, consumer: str, *, count: int, block_ms: int
    ) -> list[Delivery]:
        waiting = self.waiting[stream]
        taken = [waiting.popleft() for _ in range(min(count, len(waiting)))]
        if not taken:
            await asyncio.sleep(block_ms / 1000)
        return taken

    async def ack(self, stream: str, group: str, delivery_id: str) -> None:
        self.acked.append((stream, delivery_id))

    async def schedule(
        self, delayed: str, stream: str, message: Message, *, delay_seconds: float
    ) -> None:
        self.delayed[delayed].append((time.monotonic() + delay_seconds, stream, message))

    async def publish_due(self, delayed: str, *, limit: int) -> int:
        now = time.monotonic()
        due = [entry for entry in self.delayed[delayed] if entry[0] <= now][:limit]
        for entry in due:
            self.delayed[delayed].remove(entry)
            await self.publish(entry[1], entry[2])
        return len(due)

    async def pending(
        self, stream: str, group: str, *, min_idle_ms: int, count: int, after: str | None = None
    ) -> list[Pending]:
        return []

    async def claim(
        self,
        stream: str,
        group: str,
        consumer: str,
        pending: Sequence[Pending],
        *,
        min_idle_ms: int,
    ) -> list[Delivery]:
        return []


class FailingOrchestrator:
    def __init__(self, *, abort_fails: bool = False) -> None:
        self.aborted: list[tuple[uuid.UUID, str, Task | None]] = []
        self.abort_fails = abort_fails

    async def start(self, execution_id: uuid.UUID) -> list[Task]:
        raise ValueError("value out of range\nDETAIL: long driver text")

    async def complete(self, task: Task, outcome: TaskOutcome) -> list[Task]:
        raise ValueError("cannot store output")

    async def abort(self, execution_id: uuid.UUID, message: str, **kwargs: Any) -> None:
        if self.abort_fails:
            raise ConnectionError("database is down")
        self.aborted.append((execution_id, message, kwargs.get("task")))


async def run_briefly(dispatcher: QueueDispatcher) -> None:
    running = asyncio.create_task(dispatcher.run())
    await asyncio.sleep(0.05)
    await dispatcher.aclose()
    await running


def make(orchestrator: FailingOrchestrator) -> tuple[QueueDispatcher, StreamsInMemory]:
    queue = StreamsInMemory()
    dispatcher = QueueDispatcher(
        cast(Orchestrator, orchestrator),
        queue,
        name="api",
        block_ms=5,
        delayed_poll_seconds=0.005,
    )
    return dispatcher, queue


async def test_an_execution_that_cannot_start_is_aborted() -> None:
    orchestrator = FailingOrchestrator()
    dispatcher, queue = make(orchestrator)
    await dispatcher.submit(EXECUTION)

    await run_briefly(dispatcher)

    assert orchestrator.aborted == [
        (EXECUTION, "Could not start the execution: ValueError: value out of range", None)
    ]
    assert queue.acked == [(dispatcher.streams.control, "0")]


async def test_a_result_that_cannot_be_recorded_fails_its_node() -> None:
    orchestrator = FailingOrchestrator()
    dispatcher, queue = make(orchestrator)
    task = Task(EXECUTION, "fetch", 1)
    await queue.publish(
        dispatcher.streams.results, messages.result_message(task, TaskOutcome.succeeded({}))
    )

    await run_briefly(dispatcher)

    assert orchestrator.aborted == [
        (
            EXECUTION,
            "Could not record the outcome of 'fetch': ValueError: cannot store output",
            task,
        )
    ]


async def test_the_message_stays_pending_when_even_the_abort_fails() -> None:
    dispatcher, queue = make(FailingOrchestrator(abort_fails=True))
    await dispatcher.submit(EXECUTION)

    await run_briefly(dispatcher)

    assert queue.acked == []  # delivered again once recovery claims it


async def test_delayed_tasks_wait_in_the_queue_not_in_the_process() -> None:
    dispatcher, queue = make(FailingOrchestrator())
    soon = Task(EXECUTION, "soon", 2, delay_seconds=0.01)
    late = Task(EXECUTION, "late", 2, delay_seconds=60)

    await dispatcher.dispatch([soon, late, Task(EXECUTION, "now", 1)])
    await run_briefly(dispatcher)

    published = [m["node_id"] for m in queue.published[dispatcher.streams.tasks]]
    assert published == ["now", "soon"]
    # Still scheduled after the dispatcher stopped: the next one publishes it.
    [(_, stream, message)] = queue.delayed[dispatcher.streams.delayed]
    assert (stream, message["node_id"]) == (dispatcher.streams.tasks, "late")


async def test_publishing_due_tasks_survives_a_queue_error() -> None:
    dispatcher, queue = make(FailingOrchestrator())
    failures = 0
    publish_due = queue.publish_due

    async def flaky_publish_due(delayed: str, *, limit: int) -> int:
        nonlocal failures
        if failures < 2:
            failures += 1
            raise ConnectionError("redis is down")
        return await publish_due(delayed, limit=limit)

    queue.publish_due = flaky_publish_due  # type: ignore[method-assign]
    await dispatcher.dispatch([Task(EXECUTION, "retry", 2, delay_seconds=0.001)])

    await run_briefly(dispatcher)

    assert [m["node_id"] for m in queue.published[dispatcher.streams.tasks]] == ["retry"]
