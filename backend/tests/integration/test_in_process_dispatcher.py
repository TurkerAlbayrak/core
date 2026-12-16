"""The in-process dispatcher: nodes as asyncio tasks, against committing transactions."""

import asyncio
from collections.abc import AsyncIterator
from typing import ClassVar

import pytest

from flowcore.modules.executions.dispatcher import InProcessDispatcher
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.state import ExecutionStatus, NodeRunStatus
from flowcore.modules.executions.tasks import Task, TaskOutcome
from flowcore.modules.nodes.base import (
    EmptyConfig,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeResult,
)
from flowcore.modules.nodes.builtin import BUILTIN_NODES
from flowcore.modules.nodes.registry import NodeRegistry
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
        async with asyncio.timeout(2):
            await self.barrier.wait()
        return NodeResult.main([{"node": ctx.node_id}])


class BlockingNode(_TestNode):
    type = "data.test_blocking"
    started: ClassVar[asyncio.Event]

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        self.started.set()
        await asyncio.Event().wait()  # until cancelled
        raise AssertionError  # pragma: no cover


@pytest.fixture
async def dispatcher(committing_sessions: Sessions) -> AsyncIterator[InProcessDispatcher]:
    registry = NodeRegistry()
    registry.register_all([*BUILTIN_NODES, BarrierNode, BlockingNode])
    dispatcher = InProcessDispatcher(Orchestrator(committing_sessions, registry))
    yield dispatcher
    await dispatcher.aclose()


async def test_independent_nodes_run_in_parallel(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher
) -> None:
    BarrierNode.barrier = asyncio.Barrier(2)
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
    execution_id = await create_execution(committing_sessions, definition)
    dispatcher.submit(execution_id)
    await asyncio.wait_for(dispatcher.drain(), timeout=5)

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED, execution.error
    join = next(r for r in runs if r.node_id == "join")
    assert join.input is not None
    # Fan-in waits for both parents and receives their items in edge order.
    assert join.input["items"] == [{"node": "left"}, {"node": "right"}]


async def test_cancel_stops_running_nodes_and_ignores_their_results(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher
) -> None:
    BlockingNode.started = asyncio.Event()
    definition = {
        "nodes": [node("start", "trigger.manual"), node("wait", "data.test_blocking")],
        "edges": [edge("start", "wait")],
    }
    execution_id = await create_execution(committing_sessions, definition)
    dispatcher.submit(execution_id)
    await asyncio.wait_for(BlockingNode.started.wait(), timeout=5)

    assert await dispatcher.cancel(execution_id) is True
    await asyncio.wait_for(dispatcher.drain(), timeout=5)
    assert await dispatcher.cancel(execution_id) is False  # already finished

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.CANCELLED
    assert statuses(runs)["wait"] is NodeRunStatus.CANCELLED
    late = await dispatcher.orchestrator.complete(
        Task(execution_id, "wait", 1), TaskOutcome.succeeded({"ports": {}, "metadata": {}})
    )
    assert late == []
