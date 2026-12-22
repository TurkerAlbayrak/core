"""The orchestrator against real, committing transactions, with tasks run one by one."""

import uuid
from collections import deque
from typing import Any, ClassVar

import pytest

from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.runner import execute_node
from flowcore.modules.executions.state import ExecutionStatus, NodeRunStatus
from flowcore.modules.executions.tasks import TaskOutcome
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
from tests.engine import Sessions, create_execution, edge, load, node, statuses

pytestmark = pytest.mark.integration

IF_PAID = {"conditions": [{"field": "paid", "operator": "eq", "value": True}]}


class _TestNode(Node[EmptyConfig]):
    category = NodeCategory.DATA
    title = "Test"
    default_timeout_seconds = 5


class FlakyNode(_TestNode):
    """Fails with a transient error until it has been called ``failures + 1`` times."""

    type = "data.test_flaky"
    failures: ClassVar[int] = 0

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        if ctx.attempt <= FlakyNode.failures:
            raise NodeError("upstream unavailable", kind=ErrorKind.TRANSIENT)
        return NodeResult.main(items, attempt=ctx.attempt)


class BrokenNode(_TestNode):
    type = "data.test_broken"

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        raise NodeError("bad request")


@pytest.fixture
def orchestrator(committing_sessions: Sessions) -> Orchestrator:
    registry = NodeRegistry()
    registry.register_all([*BUILTIN_NODES, FlakyNode, BrokenNode])
    return Orchestrator(committing_sessions, registry)


async def drive(orchestrator: Orchestrator, execution_id: uuid.UUID) -> None:
    """Run every task one after another, ignoring retry delays."""
    queue = deque(await orchestrator.start(execution_id))
    while queue:
        task = queue.popleft()
        started = await orchestrator.begin(task, worker_id="test-worker")
        if started is not None:
            queue.extend(await orchestrator.complete(task, await execute_node(started, task)))


async def run(
    sessions: Sessions,
    orchestrator: Orchestrator,
    definition: dict[str, Any],
    payload: dict[str, Any] | None = None,
) -> uuid.UUID:
    execution_id = await create_execution(sessions, definition, payload)
    await drive(orchestrator, execution_id)
    return execution_id


async def test_linear_workflow_records_every_step(
    committing_sessions: Sessions, orchestrator: Orchestrator
) -> None:
    definition = {
        "nodes": [
            node("start", "trigger.manual"),
            node("greet", "data.transform", {"set": {"text": "hi {{ $node.start.output.name }}"}}),
        ],
        "edges": [edge("start", "greet")],
    }
    execution_id = await run(committing_sessions, orchestrator, definition, {"name": "Ada"})

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED
    assert execution.started_at is not None
    assert execution.finished_at is not None
    greet = next(r for r in runs if r.node_id == "greet")
    assert greet.input == {"items": [{"name": "Ada"}], "config": {"set": {"text": "hi Ada"}}}
    assert greet.output == {"ports": {"main": [{"name": "Ada", "text": "hi Ada"}]}, "metadata": {}}
    assert greet.worker_id == "test-worker"
    assert greet.handled_at is not None


async def test_unselected_branch_is_skipped(
    committing_sessions: Sessions, orchestrator: Orchestrator
) -> None:
    definition = {
        "nodes": [
            node("start", "trigger.manual"),
            node("check", "logic.if", IF_PAID),
            node("ship", "data.transform", {"set": {"shipped": True}}),
            node("notify", "data.transform", {"set": {"notified": True}}),
            node("remind", "data.transform", {"set": {"reminded": True}}),
            node("log", "data.transform", {"set": {"logged": True}}),
        ],
        "edges": [
            edge("start", "check"),
            edge("check", "ship", "true"),
            edge("ship", "notify"),
            edge("check", "remind", "false"),
            edge("notify", "log"),
            edge("remind", "log"),
        ],
    }
    execution_id = await run(committing_sessions, orchestrator, definition, {"paid": False})

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED
    assert statuses(runs) == {
        "start": NodeRunStatus.SUCCEEDED,
        "check": NodeRunStatus.SUCCEEDED,
        "ship": NodeRunStatus.SKIPPED,
        "notify": NodeRunStatus.SKIPPED,
        "remind": NodeRunStatus.SUCCEEDED,
        "log": NodeRunStatus.SUCCEEDED,
    }


async def test_failed_node_fails_the_execution_and_skips_the_rest(
    committing_sessions: Sessions, orchestrator: Orchestrator
) -> None:
    definition = {
        "nodes": [
            node("start", "trigger.manual"),
            node("call", "data.test_broken"),
            node("after", "data.transform", {"set": {"x": 1}}),
        ],
        "edges": [edge("start", "call"), edge("call", "after")],
    }
    execution_id = await run(committing_sessions, orchestrator, definition)

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.FAILED
    assert execution.error == {
        "node_id": "call",
        "attempt": 1,
        "kind": "permanent",
        "message": "bad request",
    }
    assert statuses(runs)["after"] is NodeRunStatus.SKIPPED


async def test_unresolvable_config_fails_without_running(
    committing_sessions: Sessions, orchestrator: Orchestrator
) -> None:
    definition = {
        "nodes": [
            node("start", "trigger.manual"),
            node("bad", "data.transform", {"set": {"x": "{{ $node.start.output.a > 1 }}"}}),
        ],
        "edges": [edge("start", "bad")],
    }
    execution_id = await run(committing_sessions, orchestrator, definition, {"a": "text"})

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.FAILED
    assert execution.error is not None
    assert execution.error["kind"] == "user"
    bad = next(r for r in runs if r.node_id == "bad")
    assert bad.status is NodeRunStatus.FAILED
    assert bad.worker_id is None


async def test_transient_failure_is_retried_as_a_new_attempt(
    committing_sessions: Sessions, orchestrator: Orchestrator
) -> None:
    FlakyNode.failures = 2
    retry = {"max_attempts": 3, "backoff": "fixed", "delay_seconds": 0}
    definition = {
        "nodes": [node("start", "trigger.manual"), node("call", "data.test_flaky", retry=retry)],
        "edges": [edge("start", "call")],
    }
    execution_id = await run(committing_sessions, orchestrator, definition)

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED
    attempts = [(r.attempt, r.status) for r in runs if r.node_id == "call"]
    assert attempts == [
        (1, NodeRunStatus.FAILED),
        (2, NodeRunStatus.FAILED),
        (3, NodeRunStatus.SUCCEEDED),
    ]


async def test_retries_run_out(committing_sessions: Sessions, orchestrator: Orchestrator) -> None:
    FlakyNode.failures = 5
    retry = {"max_attempts": 2, "delay_seconds": 0}
    definition = {
        "nodes": [node("start", "trigger.manual"), node("call", "data.test_flaky", retry=retry)],
        "edges": [edge("start", "call")],
    }
    execution_id = await run(committing_sessions, orchestrator, definition)

    execution, _ = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.FAILED
    assert execution.error is not None
    assert (execution.error["attempt"], execution.error["kind"]) == (2, "transient")


async def test_duplicate_outcome_and_second_start_change_nothing(
    committing_sessions: Sessions, orchestrator: Orchestrator
) -> None:
    definition = {"nodes": [node("start", "trigger.manual")], "edges": []}
    execution_id = await create_execution(committing_sessions, definition)

    (task,) = await orchestrator.start(execution_id)
    assert await orchestrator.start(execution_id) == []
    assert await orchestrator.begin(task, worker_id="w") is not None
    assert await orchestrator.begin(task, worker_id="w") is None  # delivered twice
    outcome = TaskOutcome.succeeded({"ports": {"main": [{}]}, "metadata": {}})
    assert await orchestrator.complete(task, outcome) == []
    assert await orchestrator.complete(task, outcome) == []

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED
    assert len(runs) == 1


async def test_a_takeover_restarts_a_running_task_on_the_new_worker(
    committing_sessions: Sessions, orchestrator: Orchestrator
) -> None:
    definition = {"nodes": [node("start", "trigger.manual")], "edges": []}
    execution_id = await create_execution(committing_sessions, definition)
    (task,) = await orchestrator.start(execution_id)
    assert await orchestrator.begin(task, worker_id="dead") is not None

    assert await orchestrator.begin(task, worker_id="w2", takeover=True) is not None

    _, (run,) = await load(committing_sessions, execution_id)
    assert (run.status, run.attempt, run.worker_id) == (NodeRunStatus.RUNNING, 1, "w2")
    outcome = TaskOutcome.succeeded({"ports": {"main": [{}]}, "metadata": {}})
    await orchestrator.complete(task, outcome)
    # A task that finished meanwhile is not run again, even when taken over.
    assert await orchestrator.begin(task, worker_id="w3", takeover=True) is None


async def test_version_that_no_longer_compiles_fails_at_start(
    committing_sessions: Sessions, orchestrator: Orchestrator
) -> None:
    definition = {"nodes": [node("start", "trigger.manual"), node("x", "removed.type")]}
    execution_id = await create_execution(committing_sessions, definition)

    assert await orchestrator.start(execution_id) == []

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.FAILED
    assert execution.error is not None
    assert execution.error["kind"] == "user"
    assert runs == []


async def test_cancel_before_a_task_runs(
    committing_sessions: Sessions, orchestrator: Orchestrator
) -> None:
    definition = {"nodes": [node("start", "trigger.manual")], "edges": []}
    execution_id = await create_execution(committing_sessions, definition)
    (task,) = await orchestrator.start(execution_id)

    assert await orchestrator.cancel(execution_id) is True
    assert await orchestrator.cancel(execution_id) is False  # already finished
    assert await orchestrator.begin(task, worker_id="w") is None
    late = TaskOutcome.succeeded({"ports": {"main": [{}]}, "metadata": {}})
    assert await orchestrator.complete(task, late) == []

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.CANCELLED
    assert statuses(runs) == {"start": NodeRunStatus.CANCELLED}
