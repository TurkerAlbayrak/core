from typing import Any

import pytest

from flowcore.modules.executions.dag import (
    CycleError,
    DagCache,
    InvalidWorkflowError,
    compile_dag,
    topological_order,
)
from flowcore.modules.nodes.builtin import BUILTIN_NODES
from flowcore.modules.nodes.builtin.logic.if_else import IfElseNode
from flowcore.modules.nodes.registry import NodeRegistry
from tests.workflow_definitions import cyclic_definition, simple_definition


@pytest.fixture
def registry() -> NodeRegistry:
    result = NodeRegistry()
    result.register_all(BUILTIN_NODES)
    return result


def transform(node_id: str) -> dict[str, Any]:
    return {"id": node_id, "type": "data.transform", "config": {"set": {node_id: True}}}


def diamond() -> dict[str, Any]:
    """start → check → (true: left, false: right) → join, plus start → join."""
    return {
        "nodes": [
            {"id": "start", "type": "trigger.manual"},
            transform("join"),
            {
                "id": "check",
                "type": "logic.if",
                "config": {"conditions": [{"field": "x", "operator": "exists"}]},
            },
            transform("right"),
            transform("left"),
        ],
        "edges": [
            {"from": "start", "to": "check"},
            {"from": "check", "from_port": "true", "to": "left"},
            {"from": "check", "from_port": "false", "to": "right"},
            {"from": "left", "to": "join"},
            {"from": "right", "to": "join"},
            {"from": "start", "to": "join"},
        ],
    }


# --- topological_order ---------------------------------------------------------------------


def test_order_respects_every_edge() -> None:
    edges = [("a", "c"), ("b", "c"), ("c", "d"), ("a", "d")]

    order = topological_order(["d", "c", "b", "a"], edges)

    for source, target in edges:
        assert order.index(source) < order.index(target)


def test_ties_follow_the_given_node_order() -> None:
    assert topological_order(["x", "b", "a"], []) == ["x", "b", "a"]
    assert topological_order(["root", "z", "y"], [("root", "z"), ("root", "y")]) == [
        "root",
        "z",
        "y",
    ]


def test_cycle_names_only_the_nodes_that_cannot_be_ordered() -> None:
    with pytest.raises(CycleError) as info:
        topological_order(["a", "b", "c", "d"], [("a", "b"), ("b", "c"), ("c", "b"), ("c", "d")])

    assert info.value.nodes == ["b", "c", "d"]
    assert "b, c, d" in str(info.value)


def test_self_loop_is_a_cycle() -> None:
    with pytest.raises(CycleError):
        topological_order(["a"], [("a", "a")])


def test_empty_graph() -> None:
    assert topological_order([], []) == []


# --- compile_dag ---------------------------------------------------------------------------


def test_compiles_nodes_edges_and_trigger(registry: NodeRegistry) -> None:
    dag = compile_dag(diamond(), registry)

    assert dag.trigger == "start"
    assert dag.order == ("start", "check", "right", "left", "join")
    assert dag.roots() == ["start"]
    assert dag.nodes["check"].node_class is IfElseNode
    assert dag.nodes["check"].id == "check"
    assert dag.children("check") == ["left", "right"]
    assert dag.parents("join") == ["left", "right", "start"]
    assert [e.source_port for e in dag.outgoing["check"]] == ["true", "false"]
    assert dag.incoming["start"] == ()


def test_ancestors_are_transitive(registry: NodeRegistry) -> None:
    dag = compile_dag(diamond(), registry)

    assert dag.ancestors["start"] == frozenset()
    assert dag.ancestors["left"] == {"start", "check"}
    assert dag.ancestors["join"] == {"start", "check", "left", "right"}


def test_compiled_dag_is_read_only(registry: NodeRegistry) -> None:
    dag = compile_dag(simple_definition(), registry)

    with pytest.raises(TypeError):
        dag.nodes["other"] = dag.nodes["start"]  # type: ignore[index]


def test_invalid_definition_reports_every_issue(registry: NodeRegistry) -> None:
    with pytest.raises(InvalidWorkflowError) as info:
        compile_dag(cyclic_definition(), registry)

    assert info.value.code == "workflow.invalid_definition"
    assert [d.type for d in info.value.details] == ["workflow.cycle"]
    assert info.value.details[0].loc == ["definition", "edges"]


def test_malformed_document_is_rejected(registry: NodeRegistry) -> None:
    with pytest.raises(InvalidWorkflowError) as info:
        compile_dag({"nodes": "not a list"}, registry)

    assert info.value.details[0].type == "definition.invalid"


# --- DagCache ------------------------------------------------------------------------------


def test_cache_compiles_each_checksum_once(registry: NodeRegistry) -> None:
    cache = DagCache(registry)

    first = cache.get("abc", simple_definition())
    second = cache.get("abc", {"ignored": "because the checksum is known"})

    assert first is second
    assert len(cache) == 1


def test_cache_evicts_the_least_recently_used(registry: NodeRegistry) -> None:
    cache = DagCache(registry, max_size=2)
    a = cache.get("a", simple_definition(1))
    cache.get("b", simple_definition(2))
    cache.get("a", simple_definition(1))  # a is now the most recent
    cache.get("c", simple_definition(3))  # evicts b

    assert len(cache) == 2
    assert cache.get("a", None) is a
    with pytest.raises(InvalidWorkflowError):
        cache.get("b", None)  # recompiled from the (missing) document
