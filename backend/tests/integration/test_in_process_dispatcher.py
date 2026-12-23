"""The in-process dispatcher: nodes as asyncio tasks, against committing transactions."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import ClassVar

import pytest

from flowcore.modules.executions import data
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


class NulNode(_TestNode):
    """Returns what a binary HTTP body decoded as text can look like."""

    type = "data.test_nul"

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        return NodeResult.main([{"body": "PK\x03\x04\x00\x00"}])


class LimitedNode(_TestNode):
    """Records how many copies of it run at the same time."""

    type = "data.test_limited"
    max_concurrency = 1
    running: ClassVar[int] = 0
    peak: ClassVar[int] = 0

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        cls = type(self)
        cls.running += 1
        cls.peak = max(cls.peak, cls.running)
        await asyncio.sleep(0.05)
        cls.running -= 1
        return NodeResult.main([{"node": ctx.node_id}])


NUL_WORKFLOW = {
    "nodes": [node("start", "trigger.manual"), node("fetch", "data.test_nul")],
    "edges": [edge("start", "fetch")],
}


@pytest.fixture
async def dispatcher(committing_sessions: Sessions) -> AsyncIterator[InProcessDispatcher]:
    registry = NodeRegistry()
    registry.register_all([*BUILTIN_NODES, BarrierNode, BlockingNode, NulNode, LimitedNode])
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
    await dispatcher.submit(execution_id)
    await asyncio.wait_for(dispatcher.drain(), timeout=5)

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED, execution.error
    join = next(r for r in runs if r.node_id == "join")
    assert join.input is not None
    # Fan-in waits for both parents and receives their items in edge order.
    assert join.input["items"] == [{"node": "left"}, {"node": "right"}]


async def test_max_concurrency_caps_runs_of_a_node_type(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher
) -> None:
    LimitedNode.running = LimitedNode.peak = 0
    branches = ["a", "b", "c"]
    definition = {
        "nodes": [node("start", "trigger.manual")]
        + [node(b, "data.test_limited", timeout_seconds=1) for b in branches],
        "edges": [edge("start", b) for b in branches],
    }
    execution_id = await create_execution(committing_sessions, definition)
    await dispatcher.submit(execution_id)
    await asyncio.wait_for(dispatcher.drain(), timeout=5)

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED, execution.error
    assert LimitedNode.peak == 1
    assert {r.node_id for r in runs if r.status is NodeRunStatus.SUCCEEDED} >= set(branches)


async def test_switch_routes_and_merge_joins_by_input_port(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher
) -> None:
    rules = [
        {"port": "big", "conditions": [{"field": "total", "operator": "gte", "value": 100}]},
        {"port": "small", "conditions": [{"field": "total", "operator": "lt", "value": 100}]},
    ]
    definition = {
        "nodes": [
            node("start", "trigger.manual"),
            node("route", "logic.switch", {"rules": rules, "fallback_port": None}),
            node("big", "data.transform", {"set": {"size": "big"}}),
            node("small", "data.transform", {"set": {"size": "small"}}),
            node("info", "data.transform", {"keep": ["customer"]}),
            node("join", "logic.merge", {"mode": "by_index"}),
        ],
        "edges": [
            edge("start", "route"),
            edge("route", "big", "big"),
            edge("route", "small", "small"),
            {"from": "big", "to": "join", "to_port": "a"},
            {"from": "small", "to": "join", "to_port": "a"},
            edge("start", "info"),
            {"from": "info", "to": "join", "to_port": "b"},
        ],
    }
    payload = {"total": 250, "customer": "Ada"}
    execution_id = await create_execution(committing_sessions, definition, payload)
    await dispatcher.submit(execution_id)
    await asyncio.wait_for(dispatcher.drain(), timeout=5)

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED, execution.error
    assert statuses(runs)["small"] is NodeRunStatus.SKIPPED
    join = next(r for r in runs if r.node_id == "join")
    assert join.input is not None
    assert join.input["ports"] == {"a": [{**payload, "size": "big"}], "b": [{"customer": "Ada"}]}
    assert join.output == {
        "ports": {"main": [{**payload, "size": "big"}]},
        "metadata": {"a": 1, "b": 1},
    }


async def test_cancel_stops_running_nodes_and_ignores_their_results(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher
) -> None:
    BlockingNode.started = asyncio.Event()
    definition = {
        "nodes": [node("start", "trigger.manual"), node("wait", "data.test_blocking")],
        "edges": [edge("start", "wait")],
    }
    execution_id = await create_execution(committing_sessions, definition)
    await dispatcher.submit(execution_id)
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


async def run_to_end(dispatcher: InProcessDispatcher, execution_id: uuid.UUID) -> None:
    await dispatcher.submit(execution_id)
    await asyncio.wait_for(dispatcher.drain(), timeout=5)


async def test_output_with_a_nul_character_fails_the_node(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher
) -> None:
    execution_id = await create_execution(committing_sessions, NUL_WORKFLOW)

    await run_to_end(dispatcher, execution_id)

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.FAILED
    assert execution.error is not None
    assert execution.error["node_id"] == "fetch"
    assert execution.error["kind"] == "permanent"
    assert "NUL character" in execution.error["message"]
    assert statuses(runs)["fetch"] is NodeRunStatus.FAILED


async def test_an_outcome_the_database_refuses_fails_the_execution(
    committing_sessions: Sessions,
    dispatcher: InProcessDispatcher,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Without the NUL check the output reaches PostgreSQL, which refuses it. The
    # execution used to stay running forever.
    monkeypatch.setattr(data, "contains_nul", lambda _: False)
    execution_id = await create_execution(committing_sessions, NUL_WORKFLOW)

    await run_to_end(dispatcher, execution_id)

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.FAILED
    assert execution.error is not None
    assert execution.error["node_id"] == "fetch"
    assert execution.error["message"].startswith("Could not record the outcome of 'fetch': ")
    assert "\x00" not in execution.error["message"]
    assert statuses(runs) == {"start": NodeRunStatus.SUCCEEDED, "fetch": NodeRunStatus.FAILED}


async def test_a_start_that_cannot_be_recorded_fails_the_execution(
    committing_sessions: Sessions,
    dispatcher: InProcessDispatcher,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken_start(execution_id: uuid.UUID) -> list[Task]:
        raise RuntimeError("connection reset\nwith details")

    monkeypatch.setattr(dispatcher.orchestrator, "start", broken_start)
    execution_id = await create_execution(committing_sessions, NUL_WORKFLOW)

    await run_to_end(dispatcher, execution_id)

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.FAILED
    assert execution.error == {
        "kind": "permanent",
        "message": "Could not start the execution: RuntimeError: connection reset",
    }
    assert runs == []
