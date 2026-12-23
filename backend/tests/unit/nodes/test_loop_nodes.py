"""Loop and Parallel: sub-flows run once per item."""

import asyncio
import uuid
from typing import Any

import pytest

from flowcore.modules.nodes.base import ErrorKind, Item, NodeContext, NodeError, NodeResult
from flowcore.modules.nodes.builtin.data.transform import TransformNode
from flowcore.modules.nodes.builtin.logic.loop import (
    LoopConfig,
    LoopNode,
    ParallelConfig,
    ParallelNode,
)

CTX = NodeContext(node_id="each")


def step(type_: str, **config: Any) -> dict[str, Any]:
    return {"type": type_, "config": config}


def loop(*steps: dict[str, Any], **options: Any) -> LoopNode:
    return LoopNode(LoopConfig.model_validate({"steps": list(steps), **options}))


def parallel(*steps: dict[str, Any], **options: Any) -> ParallelNode:
    return ParallelNode(ParallelConfig.model_validate({"steps": list(steps), **options}))


def codes(node: LoopNode | ParallelNode) -> list[tuple[str, tuple[str | int, ...]]]:
    return [(issue.code, issue.path) for issue in node.validate()]


async def test_loop_runs_the_steps_for_each_item_with_its_variables() -> None:
    node = loop(
        step("data.transform", set={"label": "#{{ $loop.index }}: {{ $input.item.name }}"}),
        step("data.transform", set={"original": "{{ $loop.item.name }}"}, remove=["name"]),
    )
    result = await node.execute(CTX, [{"name": "a"}, {"name": "b"}])
    assert result.outputs["main"] == [
        {"label": "#0: a", "original": "a"},
        {"label": "#1: b", "original": "b"},
    ]
    assert result.metadata == {"iterations": 2}


async def test_an_iteration_ends_when_a_step_outputs_nothing() -> None:
    keep_big = step("logic.filter", conditions=[{"field": "n", "operator": "gt", "value": 1}])
    node = loop(keep_big, step("data.transform", set={"big": True}))
    result = await node.execute(CTX, [{"n": 1}, {"n": 2}])
    assert result.outputs["main"] == [{"n": 2, "big": True}]


async def test_loops_can_be_nested() -> None:
    inner = step("logic.loop", steps=[step("data.transform", set={"depth": 2})])
    node = loop(inner)
    assert codes(node) == []
    result = await node.execute(CTX, [{}])
    assert result.outputs["main"] == [{"depth": 2}]


async def test_parallel_runs_iterations_at_once_and_keeps_order() -> None:
    node = parallel(step("data.transform", set={"seen": "{{ $loop.index }}"}), concurrency=3)
    items: list[Item] = [{"i": i} for i in range(5)]
    result = await node.execute(CTX, items)
    assert result.outputs["main"] == [{"i": i, "seen": i} for i in range(5)]


async def test_parallel_overlaps_iterations_up_to_its_concurrency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running = peak = 0

    async def slow_iterate(self: Any, ctx: NodeContext, index: int, item: Item) -> list[Item]:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return [item]

    monkeypatch.setattr(ParallelNode, "_iterate", slow_iterate)
    node = parallel(step("data.transform", set={"x": 1}), concurrency=2)
    await node.execute(CTX, [{} for _ in range(6)])
    assert peak == 2


@pytest.mark.parametrize("make", [loop, parallel])
async def test_every_item_and_step_has_its_own_idempotency_key(
    make: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys: list[str] = []
    execute = TransformNode.execute

    async def recording(self: TransformNode, ctx: NodeContext, items: list[Item]) -> NodeResult:
        keys.append(ctx.idempotency_key)
        return await execute(self, ctx, items)

    monkeypatch.setattr(TransformNode, "execute", recording)
    send = step("data.transform", set={"sent": True})
    # Each item goes through two steps, then through a nested loop.
    node = make(send, send, step("logic.loop", steps=[send]))
    ctx = NodeContext(node_id="each", execution_id=uuid.uuid4(), attempt=2)

    await node.execute(ctx, [{"order": 1}, {"order": 2}, {"order": 3}])
    first = sorted(keys)
    assert len(first) == len(set(first)) == 9
    assert f"{ctx.execution_id}:each.2.1:2" in first
    assert f"{ctx.execution_id}:each.2.2.0.0:2" in first

    keys.clear()
    await node.execute(ctx, [{"order": 1}, {"order": 2}, {"order": 3}])  # delivered again
    assert sorted(keys) == first


@pytest.mark.parametrize("make", [loop, parallel])
async def test_a_failing_step_fails_the_node_with_its_kind(make: Any) -> None:
    bad = step("data.transform", set={"x": "{{ $input.item.missing > 1 }}"})
    node = make(step("data.transform", set={"ok": True}), bad)
    with pytest.raises(NodeError, match=r"Item 0, step 1 \(data.transform\)") as caught:
        await node.execute(CTX, [{"a": 1}, {"a": 2}])
    assert caught.value.kind is ErrorKind.USER


async def test_too_many_items_fail() -> None:
    node = loop(step("data.transform", set={"x": 1}), max_items=1)
    with pytest.raises(NodeError, match="exceed max_items") as caught:
        await node.execute(CTX, [{}, {}])
    assert caught.value.kind is ErrorKind.USER


def test_steps_are_validated() -> None:
    node = loop(
        step("data.nope"),
        step("trigger.manual"),
        step("logic.if", conditions=[{"field": "a", "operator": "eq", "value": 1}]),
        step("data.transform", set={"x": "{{ $node.start.output }}", "y": "{{ 1 + }}"}),
        step("data.transform", rename="not a dict"),
        step("logic.filter", conditions=[{"field": "a", "operator": "gt"}]),
    )
    assert codes(node) == [
        ("node.unknown_type", ("steps", 0)),
        ("config.invalid_step", ("steps", 1, "type")),
        ("config.invalid_step", ("steps", 2, "type")),
        ("expression.unknown_variable", ("steps", 3, "config", "set", "x")),
        ("expression.invalid", ("steps", 3, "config", "set", "y")),
        ("node.invalid_config", ("steps", 4, "config", "rename")),
        ("config.value_required", ("steps", 5, "config", "conditions", 0, "value")),
    ]


def test_nesting_is_limited() -> None:
    level4 = step("logic.loop", steps=[step("data.transform", set={"x": 1})])
    level3 = step("logic.parallel", steps=[level4])
    level2 = step("logic.loop", steps=[level3])
    assert ("config.too_deep", ("steps",)) in codes(loop(level2))
    assert codes(loop(level3)) == []


def test_merge_cannot_be_a_step() -> None:
    assert codes(loop(step("logic.merge"))) == [("config.invalid_step", ("steps", 0, "type"))]
