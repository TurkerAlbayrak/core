"""The distributed engine: an orchestrator and several workers talking over Redis Streams.

Everything runs in the test's event loop, but only through the queue and the database,
exactly as separate processes would.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import ClassVar

import pytest
from redis.asyncio import Redis

from flowcore.models import Execution
from flowcore.modules.executions import messages
from flowcore.modules.executions.messages import ORCHESTRATORS, WORKERS, Streams
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.queue_dispatcher import QueueDispatcher
from flowcore.modules.executions.runner import execute_node
from flowcore.modules.executions.state import EXECUTION_TERMINAL, ExecutionStatus, NodeRunStatus
from flowcore.modules.executions.worker import Worker
from flowcore.modules.nodes.base import (
    EmptyConfig,
    ErrorKind,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeError,
    NodeResult,
)
from flowcore.modules.nodes.builtin import BUILTIN_NODES
from flowcore.modules.nodes.registry import NodeRegistry
from flowcore.modules.queue.redis_streams import RedisStreamsQueue
from tests.engine import Sessions, create_execution, edge, load, node, statuses

pytestmark = pytest.mark.integration


class _TestNode(Node[EmptyConfig]):
    category = NodeCategory.DATA
    title = "Test"
    default_timeout_seconds = 5


class BarrierNode(_TestNode):
    """Succeeds only if ``parties`` copies of it run at the same time."""

    type = "data.test_barrier"
    barrier: ClassVar[asyncio.Barrier]

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        async with asyncio.timeout(3):
            await self.barrier.wait()
        return NodeResult.main([{"node": ctx.node_id}])


class FlakyNode(_TestNode):
    """Fails with a transient error on its first attempt."""

    type = "data.test_flaky"

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        if ctx.attempt == 1:
            raise NodeError("upstream unavailable", kind=ErrorKind.TRANSIENT)
        return NodeResult.main([{"attempt": ctx.attempt}])


class CountingNode(_TestNode):
    """Records the idempotency key of every run."""

    type = "data.test_counting"
    keys: ClassVar[list[str]]

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        self.keys.append(ctx.idempotency_key)
        await asyncio.sleep(0.05)  # long enough for a second delivery to arrive meanwhile
        return NodeResult.main(items)


class BlockingNode(_TestNode):
    type = "data.test_blocking"
    started: ClassVar[asyncio.Event]

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        self.started.set()
        await asyncio.Event().wait()  # until cancelled
        raise AssertionError  # pragma: no cover


type StartWorker = Callable[..., Awaitable[Worker]]


@pytest.fixture
def streams(key_prefix: str) -> Streams:
    return Streams(key_prefix)


@pytest.fixture
def orchestrator(committing_sessions: Sessions) -> Orchestrator:
    registry = NodeRegistry()
    registry.register_all([*BUILTIN_NODES, BarrierNode, FlakyNode, BlockingNode, CountingNode])
    return Orchestrator(committing_sessions, registry)


@pytest.fixture
async def dispatcher(
    orchestrator: Orchestrator, redis: Redis, streams: Streams
) -> AsyncIterator[QueueDispatcher]:
    dispatcher = make_dispatcher(orchestrator, redis, streams, "api-1")
    running = asyncio.create_task(dispatcher.run())
    yield dispatcher
    await dispatcher.aclose()
    await running


def make_dispatcher(
    orchestrator: Orchestrator, redis: Redis, streams: Streams, name: str
) -> QueueDispatcher:
    return QueueDispatcher(
        orchestrator,
        RedisStreamsQueue(redis),
        name=name,
        streams=streams,
        block_ms=50,
        delayed_poll_seconds=0.02,
    )


@pytest.fixture
async def start_worker(
    orchestrator: Orchestrator, redis: Redis, streams: Streams
) -> AsyncIterator[StartWorker]:
    started: list[tuple[Worker, asyncio.Task[None]]] = []

    async def start(worker_id: str, *, concurrency: int = 10) -> Worker:
        worker = Worker(
            orchestrator,
            RedisStreamsQueue(redis),
            worker_id=worker_id,
            streams=streams,
            concurrency=concurrency,
            block_ms=50,
        )
        started.append((worker, asyncio.create_task(worker.run())))
        return worker

    yield start
    for worker, running in started:
        await worker.aclose(grace_seconds=0.1)
        await running


async def wait_until_finished(sessions: Sessions, execution_id: uuid.UUID) -> Execution:
    for _ in range(500):
        execution, _ = await load(sessions, execution_id)
        if execution.status in EXECUTION_TERMINAL:
            return execution
        await asyncio.sleep(0.02)
    raise AssertionError("The execution did not finish within 10 s")


async def test_tasks_are_spread_over_several_workers(
    committing_sessions: Sessions, dispatcher: QueueDispatcher, start_worker: StartWorker
) -> None:
    # Each worker runs one task at a time, so both barrier nodes can only meet if the
    # two workers run one each.
    BarrierNode.barrier = asyncio.Barrier(2)
    await start_worker("worker-a", concurrency=1)
    await start_worker("worker-b", concurrency=1)
    definition = {
        "nodes": [
            node("start", "trigger.manual"),
            node("left", "data.test_barrier"),
            node("right", "data.test_barrier"),
            node("join", "data.transform", {"set": {"joined": True}}),
        ],
        "edges": [
            edge("start", "left"),
            edge("start", "right"),
            edge("left", "join"),
            edge("right", "join"),
        ],
    }
    execution_id = await create_execution(committing_sessions, definition, {"order": 7})
    await dispatcher.submit(execution_id)

    execution = await wait_until_finished(committing_sessions, execution_id)

    assert execution.status is ExecutionStatus.SUCCEEDED, execution.error
    _, runs = await load(committing_sessions, execution_id)
    workers = {run.node_id: run.worker_id for run in runs}
    assert {workers["left"], workers["right"]} == {"worker-a", "worker-b"}
    join = next(run for run in runs if run.node_id == "join")
    assert join.input is not None
    assert join.input["items"] == [{"node": "left"}, {"node": "right"}]


async def test_a_retry_goes_back_through_the_queue(
    committing_sessions: Sessions, dispatcher: QueueDispatcher, start_worker: StartWorker
) -> None:
    await start_worker("worker-a")
    retry = {"max_attempts": 2, "backoff": "fixed", "delay_seconds": 0.05}
    definition = {
        "nodes": [node("start", "trigger.manual"), node("call", "data.test_flaky", retry=retry)],
        "edges": [edge("start", "call")],
    }
    execution_id = await create_execution(committing_sessions, definition)
    await dispatcher.submit(execution_id)

    execution = await wait_until_finished(committing_sessions, execution_id)

    assert execution.status is ExecutionStatus.SUCCEEDED, execution.error
    _, runs = await load(committing_sessions, execution_id)
    calls = [(run.attempt, run.status) for run in runs if run.node_id == "call"]
    assert calls == [(1, NodeRunStatus.FAILED), (2, NodeRunStatus.SUCCEEDED)]


async def test_a_retry_waiting_for_its_backoff_survives_a_restart(
    committing_sessions: Sessions,
    orchestrator: Orchestrator,
    redis: Redis,
    streams: Streams,
    start_worker: StartWorker,
) -> None:
    await start_worker("worker-a")
    retry = {"max_attempts": 2, "backoff": "fixed", "delay_seconds": 0.6}
    definition = {
        "nodes": [node("start", "trigger.manual"), node("call", "data.test_flaky", retry=retry)],
        "edges": [edge("start", "call")],
    }
    execution_id = await create_execution(committing_sessions, definition)
    first = make_dispatcher(orchestrator, redis, streams, "api-1")
    running = asyncio.create_task(first.run())
    await first.submit(execution_id)
    for _ in range(250):  # until the retry is waiting for its backoff
        if await redis.zcard(streams.delayed):
            break
        await asyncio.sleep(0.02)
    else:
        raise AssertionError("The retry was never scheduled")
    await first.aclose()
    await running

    second = make_dispatcher(orchestrator, redis, streams, "api-2")
    running = asyncio.create_task(second.run())
    try:
        execution = await wait_until_finished(committing_sessions, execution_id)
    finally:
        await second.aclose()
        await running

    assert execution.status is ExecutionStatus.SUCCEEDED, execution.error
    _, runs = await load(committing_sessions, execution_id)
    assert [(run.attempt, run.status) for run in runs if run.node_id == "call"] == [
        (1, NodeRunStatus.FAILED),
        (2, NodeRunStatus.SUCCEEDED),
    ]


async def test_a_failed_execution_is_retried_through_the_queue(
    committing_sessions: Sessions, dispatcher: QueueDispatcher, start_worker: StartWorker
) -> None:
    await start_worker("worker-a")
    definition = {  # no retry policy: the first transient error fails the execution
        "nodes": [node("start", "trigger.manual"), node("call", "data.test_flaky")],
        "edges": [edge("start", "call")],
    }
    execution_id = await create_execution(committing_sessions, definition)
    await dispatcher.submit(execution_id)
    failed = await wait_until_finished(committing_sessions, execution_id)
    assert failed.status is ExecutionStatus.FAILED

    await dispatcher.retry(execution_id, [])
    execution = await wait_until_finished(committing_sessions, execution_id)

    assert execution.status is ExecutionStatus.SUCCEEDED, execution.error
    _, runs = await load(committing_sessions, execution_id)
    assert [(run.node_id, run.attempt, run.status) for run in runs] == [
        ("start", 1, NodeRunStatus.SUCCEEDED),
        ("call", 1, NodeRunStatus.FAILED),
        ("call", 2, NodeRunStatus.SUCCEEDED),
    ]


async def test_a_task_delivered_twice_runs_once(
    committing_sessions: Sessions,
    orchestrator: Orchestrator,
    dispatcher: QueueDispatcher,
    start_worker: StartWorker,
    redis: Redis,
    streams: Streams,
) -> None:
    CountingNode.keys = []
    definition = {
        "nodes": [node("start", "trigger.manual"), node("count", "data.test_counting")],
        "edges": [edge("start", "count")],
    }
    execution_id = await create_execution(committing_sessions, definition)
    # Run the trigger by hand so the next task can be published twice.
    [trigger] = await orchestrator.start(execution_id)
    started = await orchestrator.begin(trigger, worker_id="test")
    assert started is not None
    [count] = await orchestrator.complete(trigger, await execute_node(started, trigger))
    queue = RedisStreamsQueue(redis)
    for _ in range(2):
        await queue.publish(streams.tasks, messages.task_message(count))

    await start_worker("worker-a", concurrency=1)
    await start_worker("worker-b", concurrency=1)
    execution = await wait_until_finished(committing_sessions, execution_id)

    assert execution.status is ExecutionStatus.SUCCEEDED, execution.error
    assert CountingNode.keys == [f"{execution_id}:count:1"]
    _, runs = await load(committing_sessions, execution_id)
    assert [(run.node_id, run.attempt) for run in runs] == [("start", 1), ("count", 1)]


async def test_cancel_ignores_the_result_of_a_node_still_running(
    committing_sessions: Sessions, dispatcher: QueueDispatcher, start_worker: StartWorker
) -> None:
    BlockingNode.started = asyncio.Event()
    worker = await start_worker("worker-a")
    definition = {
        "nodes": [node("start", "trigger.manual"), node("wait", "data.test_blocking")],
        "edges": [edge("start", "wait")],
    }
    execution_id = await create_execution(committing_sessions, definition)
    await dispatcher.submit(execution_id)
    await asyncio.wait_for(BlockingNode.started.wait(), timeout=5)

    assert await dispatcher.cancel(execution_id) is True
    await worker.aclose(grace_seconds=0.05)  # interrupts the node

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.CANCELLED
    assert statuses(runs) == {"start": NodeRunStatus.SUCCEEDED, "wait": NodeRunStatus.CANCELLED}


async def test_unreadable_messages_are_dropped_without_stopping_anyone(
    committing_sessions: Sessions,
    dispatcher: QueueDispatcher,
    start_worker: StartWorker,
    redis: Redis,
    streams: Streams,
) -> None:
    await start_worker("worker-a")
    queue = RedisStreamsQueue(redis)
    await queue.publish(streams.control, {"type": "execution.start", "execution_id": "?"})
    await queue.publish(streams.tasks, {"node_id": "x"})
    await queue.publish(streams.results, {"node_id": "x", "attempt": "1"})

    definition = {"nodes": [node("start", "trigger.manual")], "edges": []}
    execution_id = await create_execution(committing_sessions, definition)
    await dispatcher.submit(execution_id)
    execution = await wait_until_finished(committing_sessions, execution_id)

    assert execution.status is ExecutionStatus.SUCCEEDED
    for stream, group in [
        (streams.control, ORCHESTRATORS),
        (streams.tasks, WORKERS),
        (streams.results, ORCHESTRATORS),
    ]:
        for _ in range(100):  # the last ack may follow the final commit by a moment
            if (await redis.xpending(stream, group))["pending"] == 0:
                break
            await asyncio.sleep(0.02)
        else:
            raise AssertionError(f"Messages left pending on {stream}")


class LimitedNode(_TestNode):
    """One at a time; each run takes far longer than a worker's grace period."""

    type = "data.test_limited"
    max_concurrency = 1
    started: ClassVar[asyncio.Queue[str]]

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        self.started.put_nowait(ctx.node_id)
        await asyncio.sleep(4)
        return NodeResult.main(items)


async def test_shutdown_does_not_start_tasks_waiting_for_a_slot(
    committing_sessions: Sessions,
    orchestrator: Orchestrator,
    dispatcher: QueueDispatcher,
    start_worker: StartWorker,
    redis: Redis,
    streams: Streams,
) -> None:
    orchestrator.registry.register(LimitedNode)
    LimitedNode.started = asyncio.Queue()
    worker = await start_worker("worker-a")
    names = ["a", "b", "c"]
    definition = {
        "nodes": [
            node("start", "trigger.manual"),
            *(node(name, "data.test_limited") for name in names),
        ],
        "edges": [edge("start", name) for name in names],
    }
    execution_id = await create_execution(committing_sessions, definition)
    await dispatcher.submit(execution_id)
    running = await asyncio.wait_for(LimitedNode.started.get(), timeout=5)
    for _ in range(100):  # until the worker holds all three
        if (await redis.xpending(streams.tasks, WORKERS))["pending"] == 3:
            break
        await asyncio.sleep(0.02)

    async with asyncio.timeout(2):  # less than one more run would take
        await worker.aclose(grace_seconds=0.1)

    _, runs = await load(committing_sessions, execution_id)
    assert statuses(runs) == {
        "start": NodeRunStatus.SUCCEEDED,
        **dict.fromkeys(names, NodeRunStatus.QUEUED),
        running: NodeRunStatus.RUNNING,
    }
    assert LimitedNode.started.empty()
    # Nothing is lost: all three are still pending.
    assert (await redis.xpending(streams.tasks, WORKERS))["pending"] == 3
