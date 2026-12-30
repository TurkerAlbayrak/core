"""Manual Trigger, If/Else and Transform; the HTTP node has its own module."""

from typing import Any

import pytest
from pydantic import ValidationError

from flowcore.modules.nodes.base import ErrorKind, NodeCategory, NodeContext, NodeError
from flowcore.modules.nodes.builtin import BUILTIN_NODES
from flowcore.modules.nodes.builtin.data.transform import TransformConfig, TransformNode
from flowcore.modules.nodes.builtin.logic.if_else import IfElseConfig, IfElseNode
from flowcore.modules.nodes.builtin.trigger.manual import ManualTriggerConfig, ManualTriggerNode
from flowcore.modules.nodes.registry import NodeRegistry, get_registry

CTX = NodeContext(node_id="n")


def if_node(*conditions: dict[str, Any], combine: str = "all") -> IfElseNode:
    return IfElseNode(
        IfElseConfig.model_validate({"conditions": list(conditions), "combine": combine})
    )


def test_builtin_nodes_are_registered() -> None:
    registry = get_registry()

    assert [n.type for n in BUILTIN_NODES] == [
        "trigger.manual",
        "trigger.event",
        "logic.if",
        "logic.switch",
        "logic.filter",
        "logic.merge",
        "logic.loop",
        "logic.parallel",
        "logic.approval",
        "logic.wait",
        "data.transform",
        "data.json_parse",
        "data.csv_parse",
        "data.map",
        "data.validate",
        "integration.http_request",
        "integration.postgres",
        "integration.redis",
        "integration.smtp_email",
    ]
    assert all(node_type.type in registry for node_type in BUILTIN_NODES)


def test_builtin_nodes_pass_registry_checks() -> None:
    NodeRegistry().register_all(BUILTIN_NODES)


# --- Manual trigger --------------------------------------------------------------------


def test_manual_trigger_has_no_inputs() -> None:
    assert ManualTriggerNode.category is NodeCategory.TRIGGER
    assert ManualTriggerNode.input_ports == ()


@pytest.mark.parametrize(
    ("payload", "samples", "expected", "source"),
    [
        ([{"id": 1}], [{"id": 9}], [{"id": 1}], "payload"),
        ([], [{"id": 9}], [{"id": 9}], "sample"),
        ([], [], [{}], "empty"),
    ],
)
async def test_manual_trigger_output(
    payload: list[dict[str, Any]],
    samples: list[dict[str, Any]],
    expected: list[dict[str, Any]],
    source: str,
) -> None:
    node = ManualTriggerNode(ManualTriggerConfig(sample_items=samples))

    result = await node.execute(CTX, payload)

    assert result.outputs == {"main": expected}
    assert result.metadata == {"source": source}


async def test_manual_trigger_samples_are_not_shared_between_runs() -> None:
    node = ManualTriggerNode(ManualTriggerConfig(sample_items=[{"n": 1}]))

    first = await node.execute(CTX, [])
    first.outputs["main"][0]["n"] = 2

    second = await node.execute(CTX, [])
    assert second.outputs["main"] == [{"n": 1}]


# --- If / Else -------------------------------------------------------------------------


async def test_if_routes_items_to_true_and_false() -> None:
    node = if_node({"field": "status", "operator": "eq", "value": 200})

    result = await node.execute(CTX, [{"status": 200}, {"status": 500}, {}])

    assert result.outputs == {"true": [{"status": 200}], "false": [{"status": 500}, {}]}
    assert result.metadata == {"true": 1, "false": 2}


@pytest.mark.parametrize(
    ("operator", "value", "item", "expected"),
    [
        ("ne", 1, {"x": 2}, True),
        ("gt", 1, {"x": 2}, True),
        ("gte", 2, {"x": 2}, True),
        ("lt", 1, {"x": 2}, False),
        ("lte", 2, {"x": 2}, True),
        ("gt", 1, {"x": "text"}, False),  # incomparable types are false, not an error
        ("contains", "ell", {"x": "hello"}, True),
        ("contains", 3, {"x": [1, 2, 3]}, True),
        ("contains", "k", {"x": {"k": 1}}, True),
        ("contains", 1, {"x": 10}, False),
        ("exists", None, {"x": None}, True),
        ("exists", None, {}, False),
        ("not_exists", None, {}, True),
        ("eq", 1, {}, False),
    ],
)
def test_if_operators(operator: str, value: Any, item: dict[str, Any], expected: bool) -> None:
    node = if_node({"field": "x", "operator": operator, "value": value})

    assert node.matches(item) is expected


def test_if_reads_nested_fields() -> None:
    node = if_node({"field": "body.items.0.ok", "operator": "eq", "value": True})

    assert node.matches({"body": {"items": [{"ok": True}]}})


@pytest.mark.parametrize(("combine", "expected"), [("all", False), ("any", True)])
def test_if_combines_conditions(combine: str, expected: bool) -> None:
    node = if_node(
        {"field": "a", "operator": "eq", "value": 1},
        {"field": "b", "operator": "eq", "value": 1},
        combine=combine,
    )

    assert node.matches({"a": 1, "b": 2}) is expected


def test_if_validate_requires_values_for_binary_operators() -> None:
    node = if_node(
        {"field": "a", "operator": "eq"},
        {"field": "b", "operator": "exists"},
        {"field": "c", "operator": "contains", "value": {"k": 1}},
    )

    issues = node.validate()

    assert [(i.code, i.path) for i in issues] == [
        ("config.value_required", ("conditions", 0, "value")),
        ("config.invalid_value", ("conditions", 2, "value")),
    ]


@pytest.mark.parametrize(
    "config",
    [
        {"conditions": []},
        {"conditions": [{"field": "a", "operator": "between", "value": 1}]},
        {"conditions": [{"field": "", "operator": "eq", "value": 1}]},
        {"conditions": [{"field": "a", "operator": "eq", "value": 1}], "combine": "xor"},
    ],
)
def test_if_config_schema(config: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        IfElseNode.from_config(config)


# --- Transform -------------------------------------------------------------------------


def transform(**config: Any) -> TransformNode:
    return TransformNode(TransformConfig.model_validate(config))


async def test_transform_applies_rename_set_remove_keep_in_order() -> None:
    node = transform(
        rename={"user.name": "name"},
        set={"meta.source": "api", "name_copy": "fixed"},
        remove=["secret"],
        keep=["name", "meta", "missing"],
    )
    item = {"user": {"name": "Ada"}, "secret": "x", "other": 1}

    result = await node.execute(CTX, [item])

    assert result.outputs == {"main": [{"name": "Ada", "meta": {"source": "api"}}]}
    assert item == {"user": {"name": "Ada"}, "secret": "x", "other": 1}  # input untouched


async def test_transform_without_keep_returns_every_other_field() -> None:
    node = transform(rename={"missing": "x"}, remove=["b"])

    result = await node.execute(CTX, [{"a": 1, "b": 2}])

    assert result.outputs == {"main": [{"a": 1}]}


async def test_transform_set_values_are_not_shared_between_items() -> None:
    node = transform(set={"tags": []})

    result = await node.execute(CTX, [{}, {}])
    result.outputs["main"][0]["tags"].append("x")

    assert result.outputs["main"][1] == {"tags": []}


async def test_transform_path_conflicts_are_user_errors() -> None:
    node = transform(set={"count.total": 1})

    with pytest.raises(NodeError) as caught:
        await node.execute(CTX, [{"count": 5}])

    assert caught.value.kind is ErrorKind.USER


@pytest.mark.parametrize("path", ["orders.0.id", "orders.0", "0"])
def test_transform_keep_cannot_index_into_a_list(path: str) -> None:
    with pytest.raises(ValidationError, match="keep the whole list"):
        transform(keep=[path])


async def test_transform_keep_keeps_a_whole_list_as_a_list() -> None:
    node = transform(keep=["orders"])

    result = await node.execute(CTX, [{"orders": [{"id": 7, "x": 1}], "other": 1}])

    assert result.outputs == {"main": [{"orders": [{"id": 7, "x": 1}]}]}


def test_transform_without_operations_is_reported() -> None:
    assert [i.code for i in transform().validate()] == ["config.empty"]
    assert transform(keep=[]).validate() == []


@pytest.mark.parametrize("config", [{"remove": ["a..b"]}, {"set": {"": 1}}, {"drop": ["a"]}])
def test_transform_config_schema(config: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TransformNode.from_config(config)
