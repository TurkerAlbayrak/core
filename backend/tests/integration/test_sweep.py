"""Work that was committed but never published is found and published again."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from redis.asyncio import Redis
from sqlalchemy import update

from flowcore.models import Execution, NodeRun
from flowcore.modules.executions import messages
from flowcore.modules.executions.messages import ORCHESTRATORS, WORKERS, Streams
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.runner import execute_node
from flowcore.modules.executions.sweep import UnpublishedSweep
from flowcore.modules.executions.tasks import HIGH_PRIORITY, Lane
from flowcore.modules.nodes.registry import get_registry
from flowcore.modules.queue.redis_streams import RedisStreamsQueue
from tests.engine import Sessions, create_execution, edge, load, node

pytestmark = pytest.mark.integration

DEFINITION = {
    "nodes": [node("start", "trigger.manual"), node("a", "data.transform", {"set": {"x": 1}})],
    "edges": [edge("start", "a")],
}


@pytest.fixture
def streams(key_prefix: str) -> Streams:
    return Streams(key_prefix)


@pytest.fixture
def queue(redis: Redis) -> RedisStreamsQueue:
    return RedisStreamsQueue(redis)


@pytest.fixture
def orchestrator(committing_sessions: Sessions) -> Orchestrator:
    return Orchestrator(committing_sessions, get_registry())


@pytest.fixture
def sweep(
    committing_sessions: Sessions,
    orchestrator: Orchestrator,
    queue: RedisStreamsQueue,
    redis: Redis,
    streams: Streams,
) -> UnpublishedSweep:
    return UnpublishedSweep(committing_sessions, orchestrator, queue, redis, streams)


async def age(sessions: Sessions, execution_id: uuid.UUID, seconds: int = 120) -> None:
    """Make the execution and its queued node runs look ``seconds`` old."""
    then = datetime.now(UTC) - timedelta(seconds=seconds)
    async with sessions() as session, session.begin():
        await session.execute(
            update(Execution).where(Execution.id == execution_id).values(created_at=then)
        )
        await session.execute(
            update(NodeRun)
            .where(NodeRun.execution_id == execution_id, NodeRun.scheduled_at.is_not(None))
            .values(scheduled_at=then)
        )


async def test_an_execution_nobody_was_told_about_is_started(
    committing_sessions: Sessions,
    sweep: UnpublishedSweep,
    queue: RedisStreamsQueue,
    streams: Streams,
) -> None:
    lost = await create_execution(committing_sessions, DEFINITION)
    await create_execution(committing_sessions, DEFINITION)  # recent: may still be on its way
    await age(committing_sessions, lost)

    assert await sweep.run() == 1

    await queue.ensure_group(streams.control, ORCHESTRATORS)
    [delivery] = await queue.consume(streams.control, ORCHESTRATORS, "o", count=9, block_ms=100)
    assert messages.read_start(delivery.message) == lost


@pytest.mark.parametrize(("priority", "lane"), [(0, Lane.DEFAULT), (HIGH_PRIORITY, Lane.HIGH)])
async def test_a_task_no_worker_was_told_about_is_published_in_its_lane(
    committing_sessions: Sessions,
    orchestrator: Orchestrator,
    sweep: UnpublishedSweep,
    queue: RedisStreamsQueue,
    streams: Streams,
    priority: int,
    lane: Lane,
) -> None:
    execution_id = await create_execution(committing_sessions, DEFINITION, priority=priority)
    [trigger] = await orchestrator.start(execution_id)
    started = await orchestrator.begin(trigger, worker_id="w")
    assert started is not None
    # The process dies after this commit, before it publishes the next task.
    await orchestrator.complete(trigger, await execute_node(started, trigger))
    assert await sweep.run() == 0  # too early to tell
    await age(committing_sessions, execution_id)

    assert await sweep.run() == 1
    assert await sweep.run() == 0  # not again before it is stale again

    await queue.ensure_group(streams.tasks_for(lane), WORKERS)
    [delivery] = await queue.consume(streams.tasks_for(lane), WORKERS, "w", count=9, block_ms=100)
    task = messages.read_task(delivery.message)
    assert (task.execution_id, task.node_id, task.attempt) == (execution_id, "a", 1)
    assert await orchestrator.begin(task, worker_id="w") is not None


async def test_a_backlog_is_not_made_longer(
    committing_sessions: Sessions,
    orchestrator: Orchestrator,
    sweep: UnpublishedSweep,
    queue: RedisStreamsQueue,
    redis: Redis,
    streams: Streams,
) -> None:
    waiting = await create_execution(committing_sessions, DEFINITION)
    running = await create_execution(committing_sessions, DEFINITION)
    [task] = await orchestrator.start(running)
    # Both were published; the consumers are just slow, or not running at all.
    await queue.publish(streams.control, messages.start_message(waiting))
    await queue.ensure_group(streams.tasks, WORKERS)
    await queue.publish(streams.tasks, messages.task_message(task))
    for execution_id in (waiting, running):
        await age(committing_sessions, execution_id)

    assert await sweep.run() == 0

    assert await redis.xlen(streams.control) == 1
    assert await redis.xlen(streams.tasks) == 1


async def test_finished_executions_are_left_alone(
    committing_sessions: Sessions, orchestrator: Orchestrator, sweep: UnpublishedSweep
) -> None:
    execution_id = await create_execution(committing_sessions, DEFINITION)
    await orchestrator.start(execution_id)
    stale = datetime.now(UTC) + timedelta(seconds=1)
    await orchestrator.cancel(execution_id)
    await age(committing_sessions, execution_id)

    assert await sweep.run() == 0
    assert await orchestrator.stale_tasks(execution_id, stale) == []
    execution, _ = await load(committing_sessions, execution_id)
    assert execution.finished_at is not None
