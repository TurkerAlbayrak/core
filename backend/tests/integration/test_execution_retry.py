"""Retrying a failed execution: new attempts for what failed, kept output for the rest."""

import uuid
from collections import deque
from collections.abc import Collection
from typing import ClassVar

import pytest
from redis.asyncio import Redis

from flowcore.core.errors import ConflictError, UnprocessableError
from flowcore.models import NodeRun
from flowcore.modules.executions import messages
from flowcore.modules.executions.messages import Streams
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.queue_dispatcher import QueueDispatcher
from flowcore.modules.executions.runner import execute_node
from flowcore.modules.executions.state import ExecutionStatus, NodeRunStatus
from flowcore.modules.executions.tasks import Task, TaskOutcome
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
from flowcore.modules.queue.base import Message
from flowcore.modules.queue.redis_streams import RedisStreamsQueue
from tests.engine import Sessions, create_execution, edge, load, node, statuses

pytestmark = pytest.mark.integration


class SwitchableNode(Node[EmptyConfig]):
    """Fails with a permanent error while ``broken`` is set."""

    type = "data.test_switchable"
    category = NodeCategory.DATA
    title = "Test"
    broken: ClassVar[bool] = True

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        if SwitchableNode.broken:
            raise NodeError("bad request")
        return NodeResult.main(items)


# start ─┬─ check ─ true ─ call ─ after
#        │       └ false ─ remind
#        └─ side
DEFINITION = {
    "nodes": [
        node("start", "trigger.manual"),
        node(
            "check",
            "logic.if",
            {"conditions": [{"field": "paid", "operator": "eq", "value": True}]},
        ),
        node("call", "data.test_switchable"),
        node("after", "data.transform", {"set": {"done": True}}),
        node("remind", "data.transform", {"set": {"reminded": True}}),
        node("side", "data.transform", {"set": {"side": True}}),
    ],
    "edges": [
        edge("start", "check"),
        edge("check", "call", "true"),
        edge("call", "after"),
        edge("check", "remind", "false"),
        edge("start", "side"),
    ],
}


@pytest.fixture
def orchestrator(committing_sessions: Sessions) -> Orchestrator:
    registry = NodeRegistry()
    registry.register_all([*BUILTIN_NODES, SwitchableNode])
    return Orchestrator(committing_sessions, registry)


async def drive(orchestrator: Orchestrator, tasks: list[Task]) -> None:
    queue = deque(tasks)
    while queue:
        task = queue.popleft()
        started = await orchestrator.begin(task, worker_id="test-worker")
        if started is not None:
            queue.extend(await orchestrator.complete(task, await execute_node(started, task)))


async def failed_execution(sessions: Sessions, orchestrator: Orchestrator) -> uuid.UUID:
    SwitchableNode.broken = True
    execution_id = await create_execution(sessions, DEFINITION, {"paid": True})
    await drive(orchestrator, await orchestrator.start(execution_id))
    execution, _ = await load(sessions, execution_id)
    assert execution.status is ExecutionStatus.FAILED
    return execution_id


async def retry(
    sessions: Sessions, orchestrator: Orchestrator, execution_id: uuid.UUID, nodes: Collection[str]
) -> list[NodeRun]:
    SwitchableNode.broken = False
    await drive(orchestrator, await orchestrator.retry(execution_id, nodes))
    execution, runs = await load(sessions, execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED, execution.error
    assert execution.error is None
    assert execution.finished_at is not None
    return runs


def attempts(runs: list[NodeRun]) -> dict[str, list[tuple[int, NodeRunStatus]]]:
    found: dict[str, list[tuple[int, NodeRunStatus]]] = {}
    for run in runs:
        found.setdefault(run.node_id, []).append((run.attempt, run.status))
    return found


async def test_a_retry_runs_what_did_not_succeed_and_keeps_the_rest(
    committing_sessions: Sessions, orchestrator: Orchestrator
) -> None:
    execution_id = await failed_execution(committing_sessions, orchestrator)

    runs = await retry(committing_sessions, orchestrator, execution_id, ())

    ok, failed, skipped = NodeRunStatus.SUCCEEDED, NodeRunStatus.FAILED, NodeRunStatus.SKIPPED
    assert attempts(runs) == {
        "start": [(1, ok)],
        "check": [(1, ok)],
        "side": [(1, ok)],
        "call": [(1, failed), (2, ok)],
        "after": [(1, skipped), (2, ok)],
        # Planned again and skipped again: the branch that was not taken stays so.
        "remind": [(1, skipped), (2, skipped)],
    }
    after = next(run for run in runs if run.node_id == "after" and run.attempt == 2)
    assert after.input is not None
    assert after.input["items"] == [{"paid": True}]  # read from the kept output of "call"


async def test_listed_nodes_run_again_with_everything_downstream(
    committing_sessions: Sessions, orchestrator: Orchestrator
) -> None:
    execution_id = await failed_execution(committing_sessions, orchestrator)

    runs = await retry(committing_sessions, orchestrator, execution_id, ["check"])

    latest = {run.node_id: run.attempt for run in runs}  # later attempts win
    assert latest == {"start": 1, "side": 1, "check": 2, "call": 2, "after": 2, "remind": 2}
    assert statuses(runs)["check"] is NodeRunStatus.SUCCEEDED


async def test_only_a_failed_execution_can_be_retried(
    committing_sessions: Sessions, orchestrator: Orchestrator
) -> None:
    execution_id = await failed_execution(committing_sessions, orchestrator)
    await retry(committing_sessions, orchestrator, execution_id, ())

    with pytest.raises(ConflictError) as caught:
        await orchestrator.retry(execution_id)
    assert caught.value.code == "execution.not_retryable"
    with pytest.raises(ConflictError):
        await orchestrator.retry(uuid.uuid4())


class UnreliableQueue(RedisStreamsQueue):
    """Refuses to publish while ``down``, like a Redis that cannot be reached."""

    down = False

    async def publish(self, stream: str, message: Message) -> str:
        if self.down:
            raise ConnectionError("redis is down")
        return await super().publish(stream, message)


async def test_retrying_again_publishes_what_the_first_retry_could_not(
    committing_sessions: Sessions, orchestrator: Orchestrator, redis: Redis, key_prefix: str
) -> None:
    execution_id = await failed_execution(committing_sessions, orchestrator)
    SwitchableNode.broken = False
    queue = UnreliableQueue(redis)
    streams = Streams(key_prefix)
    dispatcher = QueueDispatcher(orchestrator, queue, name="api", streams=streams)

    queue.down = True
    with pytest.raises(ConnectionError):
        await dispatcher.retry(execution_id, [])
    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.RUNNING  # committed, but no worker knows
    assert statuses(runs)["call"] is NodeRunStatus.QUEUED

    queue.down = False
    await dispatcher.retry(execution_id, [])
    await dispatcher.retry(execution_id, [])  # a duplicate does no harm

    await queue.ensure_group(streams.tasks, "test")
    deliveries = await queue.consume(streams.tasks, "test", "w", count=10, block_ms=100)
    tasks = [messages.read_task(delivery.message) for delivery in deliveries]
    assert [(task.node_id, task.attempt) for task in tasks] == [("call", 2)] * 2
    await drive(orchestrator, tasks)
    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED, execution.error
    assert attempts(runs)["call"] == [(1, NodeRunStatus.FAILED), (2, NodeRunStatus.SUCCEEDED)]


async def test_resending_a_task_keeps_its_backoff(
    committing_sessions: Sessions, orchestrator: Orchestrator
) -> None:
    policy = {"max_attempts": 2, "backoff": "fixed", "delay_seconds": 60}
    definition = {
        "nodes": [
            node("start", "trigger.manual"),
            node("call", "data.transform", {"set": {"a": 1}}, retry=policy),
        ],
        "edges": [edge("start", "call")],
    }
    execution_id = await create_execution(committing_sessions, definition)
    [start] = await orchestrator.start(execution_id)
    started = await orchestrator.begin(start, worker_id="w")
    assert started is not None
    [call] = await orchestrator.complete(start, await execute_node(started, start))
    await orchestrator.begin(call, worker_id="w")
    unavailable = TaskOutcome.failed(ErrorKind.TRANSIENT, "unavailable")
    [scheduled] = await orchestrator.complete(call, unavailable)
    assert scheduled.delay_seconds > 20  # 60 s with jitter

    [again] = await orchestrator.retry(execution_id)

    assert (again.node_id, again.attempt) == ("call", 2)
    assert scheduled.delay_seconds - 10 < again.delay_seconds <= scheduled.delay_seconds


async def test_unknown_nodes_are_rejected_before_anything_changes(
    committing_sessions: Sessions, orchestrator: Orchestrator
) -> None:
    execution_id = await failed_execution(committing_sessions, orchestrator)

    with pytest.raises(UnprocessableError) as caught:
        await orchestrator.retry(execution_id, ["call", "ghost", "nope"])

    assert caught.value.code == "execution.unknown_nodes"
    assert "ghost, nope" in str(caught.value)
    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.FAILED
    assert len(runs) == len(DEFINITION["nodes"])


async def test_a_stale_task_of_the_failed_attempt_is_ignored_after_a_retry(
    committing_sessions: Sessions, orchestrator: Orchestrator
) -> None:
    execution_id = await failed_execution(committing_sessions, orchestrator)
    SwitchableNode.broken = False
    tasks = await orchestrator.retry(execution_id)

    assert await orchestrator.begin(Task(execution_id, "call", 1), worker_id="late") is None
    await drive(orchestrator, tasks)
    execution, _ = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED
