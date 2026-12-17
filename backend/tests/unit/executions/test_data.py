import math
import uuid
from typing import Any

import pytest

from flowcore.modules.executions.dag import CompiledDag, compile_dag
from flowcore.modules.executions.data import (
    ExecutionContext,
    NodeInput,
    active_ports,
    build_scope,
    dump_result,
    ensure_items,
    gather_items,
    has_active_input,
    load_result,
    prepare_input,
    primary_items,
)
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

EXECUTION = ExecutionContext(id=uuid.UUID(int=1), input={"order_id": 7})


@pytest.fixture
def dag() -> CompiledDag:
    """start → check → (true: paid, false: unpaid) → done; start → done."""
    registry = NodeRegistry()
    registry.register_all(BUILTIN_NODES)
    condition = {"field": "total", "operator": "gt", "value": 0}
    definition: dict[str, Any] = {
        "nodes": [
            {"id": "start", "type": "trigger.manual"},
            {"id": "check", "type": "logic.if", "config": {"conditions": [condition]}},
            {
                "id": "paid",
                "type": "data.transform",
                "config": {
                    "set": {
                        "order": "{{ $execution.input.order_id }}",
                        "label": "order {{ $node.start.output.order_id }} "
                        "of {{ len($input.items) }}",
                        "first": "{{ $input.item.total }}",
                    }
                },
            },
            {"id": "unpaid", "type": "data.transform", "config": {"set": {"x": 1}}},
            {
                "id": "done",
                "type": "data.transform",
                "config": {"set": {"was_unpaid": "{{ $node.unpaid.output != null }}"}},
            },
        ],
        "edges": [
            {"from": "start", "to": "check"},
            {"from": "check", "from_port": "true", "to": "paid"},
            {"from": "check", "from_port": "false", "to": "unpaid"},
            {"from": "paid", "to": "done"},
            {"from": "unpaid", "to": "done"},
            {"from": "start", "to": "done"},
        ],
    }
    return compile_dag(definition, registry)


def results(**outputs: dict[str, list[dict[str, Any]]]) -> dict[str, NodeResult]:
    return {node_id: NodeResult(outputs=ports) for node_id, ports in outputs.items()}


# --- Items and results ---------------------------------------------------------------------


def test_ensure_items_accepts_json_objects() -> None:
    items = [{"a": 1, "b": [None, "x"]}]

    assert ensure_items(items, "Output") is items
    assert ensure_items([], "Output") == []


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ({"a": 1}, "must be a list of JSON objects"),
        ([1, 2], "must be a list of JSON objects"),
        ([{"when": object()}], "is not valid JSON"),
        ([{"x": math.nan}], "is not valid JSON"),
        ([{"body": "PK\x00"}], "contains a NUL character"),
        ([{"a": [{"b\x00": 1}]}], "contains a NUL character"),
    ],
)
def test_ensure_items_rejects(value: Any, message: str) -> None:
    with pytest.raises(NodeError, match=message) as info:
        ensure_items(value, "Output")

    assert info.value.kind is ErrorKind.PERMANENT


def test_result_round_trips_through_json() -> None:
    result = NodeResult(outputs={"true": [{"a": 1}], "false": []}, metadata={"took_ms": 3})

    data = dump_result(result, ("true", "false"))

    assert data == {"ports": {"true": [{"a": 1}], "false": []}, "metadata": {"took_ms": 3}}
    assert load_result(data) == result
    assert load_result({"ports": {"main": []}}).metadata == {}


def test_result_must_use_declared_ports_and_json_metadata() -> None:
    with pytest.raises(NodeError, match="undeclared port\\(s\\): extra"):
        dump_result(NodeResult(outputs={"main": [], "extra": []}), ("main",))
    with pytest.raises(NodeError, match="metadata is not valid JSON"):
        dump_result(NodeResult(outputs={"main": []}, metadata={"x": {1, 2}}), ("main",))
    with pytest.raises(NodeError, match="metadata contains a NUL character"):
        dump_result(NodeResult(outputs={"main": []}, metadata={"x": "\x00"}), ("main",))


def test_primary_items_and_active_ports() -> None:
    branch = NodeResult(outputs={"true": [], "false": [{"n": 2}]})

    assert primary_items(NodeResult.main([{"n": 1}])) == [{"n": 1}]
    assert primary_items(branch) == [{"n": 2}]
    assert primary_items(NodeResult(outputs={"main": []})) == []
    assert active_ports(branch) == {"false"}


# --- Gathering input -----------------------------------------------------------------------


def test_trigger_receives_the_execution_input(dag: CompiledDag) -> None:
    assert gather_items(dag, "start", {}, EXECUTION) == [{"order_id": 7}]
    assert has_active_input(dag, "start", {})


@pytest.mark.parametrize(
    ("payload", "items", "source"),
    [({}, [{"sample": True}], "sample"), ({"order_id": 7}, [{"order_id": 7}], "payload")],
)
async def test_trigger_uses_its_sample_items_without_a_payload(
    payload: dict[str, Any], items: list[dict[str, Any]], source: str
) -> None:
    registry = NodeRegistry()
    registry.register_all(BUILTIN_NODES)
    sample = {
        "id": "start",
        "type": "trigger.manual",
        "config": {"sample_items": [{"sample": True}]},
    }
    dag = compile_dag({"nodes": [sample], "edges": []}, registry)

    prepared = prepare_input(dag, "start", {}, ExecutionContext(id=uuid.UUID(int=1), input=payload))
    node = dag.nodes["start"].node_class.from_config(prepared.config)
    result = await node.execute(NodeContext(node_id="start"), prepared.items)

    assert result.outputs == {"main": items}
    assert result.metadata == {"source": source}


def test_items_follow_the_selected_port(dag: CompiledDag) -> None:
    done = results(
        start={"main": [{"total": 5}]},
        check={"true": [{"total": 5}], "false": []},
    )

    assert gather_items(dag, "paid", done, EXECUTION) == [{"total": 5}]
    assert gather_items(dag, "unpaid", done, EXECUTION) == []
    assert has_active_input(dag, "paid", done)
    assert not has_active_input(dag, "unpaid", done)


def test_merge_concatenates_active_edges_in_edge_order(dag: CompiledDag) -> None:
    done = results(start={"main": [{"s": 1}]}, paid={"main": [{"p": 1}, {"p": 2}]})

    assert gather_items(dag, "done", done, EXECUTION) == [{"p": 1}, {"p": 2}, {"s": 1}]


def test_node_without_finished_parents_has_no_input(dag: CompiledDag) -> None:
    assert not has_active_input(dag, "check", {})


# --- Expressions ---------------------------------------------------------------------------


def test_scope_exposes_only_ancestors(dag: CompiledDag) -> None:
    done = results(
        start={"main": [{"order_id": 7}]},
        check={"true": [{"total": 5}], "false": []},
        unpaid={"main": [{"x": 1}]},  # not an ancestor of paid
    )

    scope = build_scope(dag, "paid", done, [{"total": 5}], EXECUTION)

    assert set(scope["node"]) == {"start", "check"}
    assert scope["node"]["check"] == {
        "output": {"total": 5},
        "items": [{"total": 5}],
        "ports": {"true": [{"total": 5}], "false": []},
        "metadata": {},
    }
    assert scope["input"] == {"items": [{"total": 5}], "item": {"total": 5}}
    assert scope["execution"] == {"id": str(EXECUTION.id), "input": {"order_id": 7}}


def test_prepare_input_resolves_the_config(dag: CompiledDag) -> None:
    done = results(start={"main": [{"order_id": 7}]}, check={"true": [{"total": 5}]})

    prepared = prepare_input(dag, "paid", done, EXECUTION)

    assert prepared == NodeInput(
        items=[{"total": 5}],
        config={"set": {"order": 7, "label": "order 7 of 1", "first": 5}},
    )
    assert prepared.dump() == {"items": prepared.items, "config": prepared.config}
    assert dag.nodes["paid"].spec.config["set"]["order"].startswith("{{")  # not modified


def test_skipped_ancestors_read_as_null(dag: CompiledDag) -> None:
    done = results(start={"main": [{}]}, check={"true": [{}]}, paid={"main": [{}]})

    prepared = prepare_input(dag, "done", done, EXECUTION)

    assert prepared.config == {"set": {"was_unpaid": False}}
    assert build_scope(dag, "start", done, [], EXECUTION)["input"]["item"] is None


def test_expression_errors_are_user_errors(dag: CompiledDag) -> None:
    done = results(start={"main": [{}]}, check={"true": [{"total": {"nested": 1}}]})
    dag.nodes["paid"].spec.config["set"]["bad"] = "{{ $input.item.total > 1 }}"

    with pytest.raises(NodeError, match="Cannot resolve config of 'paid'") as info:
        prepare_input(dag, "paid", done, EXECUTION)

    assert info.value.kind is ErrorKind.USER


class _TwoInputNode(Node[EmptyConfig]):
    type = "data.test_two_inputs"
    category = NodeCategory.DATA
    title = "Two inputs"
    input_ports = ("a", "b")

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        return NodeResult.main(items)  # pragma: no cover - never executed here


def test_a_node_with_several_input_ports_gets_items_per_port() -> None:
    registry = NodeRegistry()
    registry.register_all([*BUILTIN_NODES, _TwoInputNode])
    dag = compile_dag(
        {
            "nodes": [
                {"id": "start", "type": "trigger.manual"},
                {"id": "left", "type": "data.transform", "config": {"set": {"x": 1}}},
                {"id": "right", "type": "data.transform", "config": {"set": {"x": 2}}},
                {"id": "join", "type": "data.test_two_inputs"},
            ],
            "edges": [
                {"from": "start", "to": "left"},
                {"from": "start", "to": "right"},
                {"from": "right", "to": "join", "to_port": "b"},
                {"from": "left", "to": "join", "to_port": "a"},
            ],
        },
        registry,
    )
    done = results(
        start={"main": [{}]}, left={"main": [{"x": 1}]}, right={"main": [{"x": 2}, {"x": 3}]}
    )

    node_input = prepare_input(dag, "join", done, EXECUTION)

    assert node_input.ports == {"a": [{"x": 1}], "b": [{"x": 2}, {"x": 3}]}
    assert node_input.items == [{"x": 1}, {"x": 2}, {"x": 3}]  # in port order
    assert NodeInput.load(node_input.dump()) == node_input


def test_ports_are_left_out_for_a_single_input_port(dag: CompiledDag) -> None:
    node_input = prepare_input(dag, "unpaid", results(start={"main": [{}]}), EXECUTION)
    assert node_input.ports is None
    assert "ports" not in node_input.dump()
    assert NodeInput.load(node_input.dump()) == node_input


def test_raw_config_fields_are_not_resolved_by_the_engine() -> None:
    registry = NodeRegistry()
    registry.register_all(BUILTIN_NODES)
    steps = [{"type": "data.transform", "config": {"set": {"i": "{{ $loop.index }}"}}}]
    config = {"steps": steps}
    dag = compile_dag(
        {
            "nodes": [
                {"id": "start", "type": "trigger.manual"},
                {"id": "each", "type": "logic.loop", "config": config},
            ],
            "edges": [{"from": "start", "to": "each"}],
        },
        registry,
    )
    node_input = prepare_input(dag, "each", results(start={"main": [{}, {}]}), EXECUTION)
    assert node_input.config == {"steps": steps}  # resolved by the Loop, per item
