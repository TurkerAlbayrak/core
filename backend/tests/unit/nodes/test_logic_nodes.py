"""Switch, Filter and Merge."""

from typing import Any

import pytest

from flowcore.modules.nodes.base import Item, NodeContext
from flowcore.modules.nodes.builtin.logic.filter import FilterConfig, FilterNode
from flowcore.modules.nodes.builtin.logic.merge import MergeConfig, MergeNode
from flowcore.modules.nodes.builtin.logic.switch import SwitchConfig, SwitchNode

CTX = NodeContext(node_id="n")


def rule(port: str, field: str, operator: str, value: Any = None) -> dict[str, Any]:
    return {"port": port, "conditions": [{"field": field, "operator": operator, "value": value}]}


def switch(*rules: dict[str, Any], **options: Any) -> SwitchNode:
    return SwitchNode(SwitchConfig.model_validate({"rules": list(rules), **options}))


# --- Switch -------------------------------------------------------------------------


def test_switch_has_a_port_per_rule_and_a_fallback() -> None:
    node = switch(rule("high", "total", "gte", 100), rule("low", "total", "lt", 100))
    assert node.outputs() == ("high", "low", "fallback")
    assert switch(rule("high", "total", "gt", 1), fallback_port=None).outputs() == ("high",)


async def test_switch_sends_items_to_the_first_matching_rule() -> None:
    node = switch(rule("high", "total", "gte", 100), rule("any", "total", "exists"))
    result = await node.execute(CTX, [{"total": 150}, {"total": 5}, {"other": 1}])
    assert result.outputs == {
        "high": [{"total": 150}],
        "any": [{"total": 5}],
        "fallback": [{"other": 1}],
    }
    assert result.metadata == {"counts": {"high": 1, "any": 1, "fallback": 1}, "dropped": 0}


async def test_switch_in_all_mode_copies_items_to_every_match() -> None:
    node = switch(rule("high", "total", "gte", 100), rule("any", "total", "exists"), mode="all")
    result = await node.execute(CTX, [{"total": 150}])
    assert result.outputs["high"] == result.outputs["any"] == [{"total": 150}]


async def test_switch_without_fallback_drops_unmatched_items() -> None:
    node = switch(rule("high", "total", "gte", 100), fallback_port=None)
    result = await node.execute(CTX, [{"total": 1}])
    assert result.outputs == {"high": []}
    assert result.metadata["dropped"] == 1


def test_switch_reports_duplicate_ports_and_missing_values() -> None:
    node = switch(rule("fallback", "a", "eq", 1), rule("x", "a", "eq", 1), rule("x", "a", "gt"))
    assert [(i.code, i.path) for i in node.validate()] == [
        ("config.duplicate_port", ("rules", 0, "port")),
        ("config.duplicate_port", ("rules", 2, "port")),
        ("config.value_required", ("rules", 2, "conditions", 0, "value")),
    ]


def test_switch_port_names_follow_edge_port_rules() -> None:
    with pytest.raises(ValueError, match="port"):
        switch(rule("Not A Port", "a", "eq", 1))


# --- Filter -------------------------------------------------------------------------


async def test_filter_keeps_matching_items() -> None:
    config = FilterConfig.model_validate(
        {
            "conditions": [
                {"field": "status", "operator": "eq", "value": "paid"},
                {"field": "total", "operator": "gt", "value": 10},
            ],
            "combine": "any",
        }
    )
    items: list[Item] = [
        {"status": "paid", "total": 1},
        {"status": "new", "total": 50},
        {"status": "new"},
    ]
    result = await FilterNode(config).execute(CTX, items)
    assert result.outputs == {"main": items[:2]}
    assert result.metadata == {"kept": 2, "dropped": 1}


def test_filter_checks_its_conditions() -> None:
    config = FilterConfig.model_validate({"conditions": [{"field": "a", "operator": "gt"}]})
    assert [i.code for i in FilterNode(config).validate()] == ["config.value_required"]


# --- Merge --------------------------------------------------------------------------


async def merge(a: list[Item], b: list[Item], **config: Any) -> list[Item]:
    node = MergeNode(MergeConfig.model_validate(config))
    ctx = NodeContext(node_id="m", inputs={"a": a, "b": b})
    result = await node.execute(ctx, a + b)
    return result.outputs["main"]


async def test_merge_appends_by_default() -> None:
    assert await merge([{"x": 1}], [{"x": 2}]) == [{"x": 1}, {"x": 2}]


async def test_merge_by_index_combines_pairs_and_keeps_the_rest() -> None:
    merged = await merge([{"x": 1, "y": 1}, {"x": 2}], [{"y": 9}], mode="by_index")
    assert merged == [{"x": 1, "y": 9}, {"x": 2}]


@pytest.mark.parametrize(
    ("join", "expected"),
    [
        ("inner", [{"id": 1, "a": True, "b": 1}, {"id": 1, "a": True, "b": 2}]),
        (
            "left",
            [{"id": 1, "a": True, "b": 1}, {"id": 1, "a": True, "b": 2}, {"id": "1"}, {"a": 0}],
        ),
    ],
)
async def test_merge_by_key_joins_equal_keys(join: str, expected: list[Item]) -> None:
    a: list[Item] = [{"id": 1, "a": True}, {"id": "1"}, {"a": 0}]
    b: list[Item] = [{"id": 1, "b": 1}, {"id": 2, "b": 0}, {"id": 1, "b": 2}, {"b": 3}]
    assert await merge(a, b, mode="by_key", key="id", join=join) == expected


async def test_merge_by_key_compares_nested_values() -> None:
    a: list[Item] = [{"k": {"x": [1, 2]}, "a": 1}]
    b: list[Item] = [{"k": {"x": [1, 2]}, "b": 1}]
    assert await merge(a, b, mode="by_key", key="k") == [{"k": {"x": [1, 2]}, "a": 1, "b": 1}]


async def test_merge_with_one_empty_side() -> None:
    assert await merge([{"x": 1}], [], mode="by_key", key="x", join="left") == [{"x": 1}]
    assert await merge([], [{"x": 1}], mode="by_index") == [{"x": 1}]


def test_merge_by_key_needs_a_key() -> None:
    node = MergeNode(MergeConfig.model_validate({"mode": "by_key"}))
    assert [(i.code, i.path) for i in node.validate()] == [("config.value_required", ("key",))]
