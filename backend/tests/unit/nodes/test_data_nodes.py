"""JSON Parser, CSV Parser, Data Mapper and Data Validator."""

from typing import Any

import pytest

from flowcore.modules.nodes.base import ErrorKind, Item, NodeContext, NodeError
from flowcore.modules.nodes.builtin.data.csv_parse import CsvParseConfig, CsvParseNode
from flowcore.modules.nodes.builtin.data.data_mapper import DataMapperConfig, DataMapperNode
from flowcore.modules.nodes.builtin.data.data_validator import (
    DataValidatorConfig,
    DataValidatorNode,
)
from flowcore.modules.nodes.builtin.data.json_parse import JsonParseConfig, JsonParseNode

CTX = NodeContext(node_id="n")


# --- JSON Parser ----------------------------------------------------------------------


async def json_node(items: list[Item], **config: Any) -> list[Item]:
    node = JsonParseNode(JsonParseConfig.model_validate(config))
    return (await node.execute(CTX, items)).outputs["main"]


async def test_json_parse_reads_a_text_field() -> None:
    items: list[Item] = [{"body": '{"id": 1, "tags": ["a"]}', "status": 200}]
    assert await json_node(items) == [{"body": {"id": 1, "tags": ["a"]}, "status": 200}]
    assert (await json_node(items, target="data"))[0]["data"] == {"id": 1, "tags": ["a"]}
    assert items[0]["body"] == '{"id": 1, "tags": ["a"]}'  # input untouched


async def test_json_stringify_writes_text() -> None:
    items: list[Item] = [{"payload": {"b": "ü", "a": [1]}}]
    result = await json_node(items, mode="stringify", field="payload", target="text")
    assert result[0]["text"] == '{"b": "ü", "a": [1]}'


@pytest.mark.parametrize(
    ("item", "message"),
    [
        ({"body": "{bad"}, "invalid JSON"),
        ({"body": "NaN"}, "NaN is not valid JSON"),
        ({"body": 5}, "is not a string"),
        ({}, "is missing"),
        ({"body": "[" + "1," * 20 + "1]"}, "longer than 10"),
    ],
)
async def test_json_parse_errors_fail_by_default(item: Item, message: str) -> None:
    with pytest.raises(NodeError, match=message) as caught:
        await json_node([item], max_length=10 if "longer" in message else 1000)
    assert caught.value.kind is ErrorKind.USER


async def test_json_parse_can_skip_or_keep_bad_items() -> None:
    items: list[Item] = [{"body": "{bad"}, {"body": "[1]"}]
    assert await json_node(items, on_error="skip") == [{"body": [1]}]
    assert await json_node(items, on_error="keep") == [{"body": "{bad"}, {"body": [1]}]


# --- CSV Parser -----------------------------------------------------------------------


async def csv_node(text: str, **config: Any) -> list[Item]:
    node = CsvParseNode(CsvParseConfig.model_validate(config))
    return (await node.execute(CTX, [{"body": text}])).outputs["main"]


async def test_csv_uses_the_header_row() -> None:
    text = 'name,city\r\nAda,"London, UK"\r\n\r\nAlan,Wilmslow\r\n'
    assert await csv_node(text) == [
        {"name": "Ada", "city": "London, UK"},
        {"name": "Alan", "city": "Wilmslow"},
    ]


async def test_csv_without_header_names_columns() -> None:
    assert await csv_node("1;2\n3;4", has_header=False, delimiter=";") == [
        {"column_1": "1", "column_2": "2"},
        {"column_1": "3", "column_2": "4"},
    ]
    assert await csv_node("h1,h2\n1,2", columns=["a", "b"]) == [{"a": "1", "b": "2"}]


async def test_csv_infers_types_when_asked() -> None:
    text = "n,f,b,zip,s\n-12,3.5,TRUE,007,x"
    assert await csv_node(text, infer_types=True) == [
        {"n": -12, "f": 3.5, "b": True, "zip": "007", "s": "x"}
    ]


async def test_csv_short_rows_get_nulls() -> None:
    assert await csv_node("a,b,c\n1") == [{"a": "1", "b": None, "c": None}]


@pytest.mark.parametrize(
    ("text", "config", "message"),
    [
        ("a,b\n1,2,3", {}, "line 2 has 3 values for 2 columns"),
        ("a,a\n1,2", {}, "repeats a column name"),
        ('a\n"unclosed', {}, "line"),
        ("a\n1\n2\n3", {"max_rows": 2}, "more than 2 rows"),
    ],
)
async def test_csv_errors(text: str, config: dict[str, Any], message: str) -> None:
    with pytest.raises(NodeError, match=message) as caught:
        await csv_node(text, **config)
    assert caught.value.kind is ErrorKind.USER


async def test_csv_needs_text() -> None:
    node = CsvParseNode(CsvParseConfig())
    with pytest.raises(NodeError, match="not a string"):
        await node.execute(CTX, [{"body": None}])


def test_csv_columns_must_be_unique() -> None:
    node = CsvParseNode(CsvParseConfig(columns=["a", "a"]))
    assert [i.code for i in node.validate()] == ["config.duplicate_column"]


# --- Data Mapper ----------------------------------------------------------------------


async def mapper(items: list[Item], **config: Any) -> list[Item]:
    node = DataMapperNode(DataMapperConfig.model_validate(config))
    return (await node.execute(CTX, items)).outputs["main"]


async def test_mapper_builds_a_new_shape() -> None:
    items: list[Item] = [{"user": {"first": "Ada", "id": 1}, "secret": "x"}]
    mappings = {"name": "user.first", "meta.user_id": "user.id", "email": "user.email"}
    assert await mapper(items, mappings=mappings) == [{"name": "Ada", "meta": {"user_id": 1}}]


async def test_mapper_missing_sources() -> None:
    items: list[Item] = [{"a": 1}]
    mappings = {"x": "a", "y": "missing"}
    assert await mapper(items, mappings=mappings, on_missing="null") == [{"x": 1, "y": None}]
    assert await mapper(items, mappings=mappings, defaults={"y": 0}) == [{"x": 1, "y": 0}]
    with pytest.raises(NodeError, match="'missing' is missing"):
        await mapper(items, mappings=mappings, on_missing="fail")


async def test_mapper_can_keep_unmapped_fields() -> None:
    items: list[Item] = [{"a": {"b": 1}, "c": 2}]
    result = await mapper(items, mappings={"a.copy": "c"}, keep_unmapped=True)
    assert result == [{"a": {"b": 1, "copy": 2}, "c": 2}]
    assert items == [{"a": {"b": 1}, "c": 2}]


# --- Data Validator -------------------------------------------------------------------


async def validate(items: list[Item], *rules: dict[str, Any]) -> dict[str, list[Item]]:
    node = DataValidatorNode(DataValidatorConfig.model_validate({"rules": list(rules)}))
    return (await node.execute(CTX, items)).outputs


async def test_validator_routes_items_and_lists_errors() -> None:
    items: list[Item] = [
        {"email": "ada@example.com", "age": 36, "tags": ["a"]},
        {"email": "not-an-email", "age": True, "tags": []},
        {"age": 7, "tags": ["a", "b", "c"]},
    ]
    outputs = await validate(
        items,
        {"field": "email", "format": "email"},
        {"field": "age", "type": "integer", "min": 18},
        {"field": "tags", "required": False, "min": 1, "max": 2},
    )
    assert outputs["valid"] == items[:1]
    assert [item["_errors"] for item in outputs["invalid"]] == [
        [
            {"field": "email", "message": "must be a valid email"},
            {"field": "age", "message": "must be of type integer"},
            {"field": "tags", "message": "length must be at least 1"},
        ],
        [
            {"field": "email", "message": "is required"},
            {"field": "age", "message": "value must be at least 18"},
            {"field": "tags", "message": "length must be at most 2"},
        ],
    ]
    assert "_errors" not in items[1]


@pytest.mark.parametrize(
    ("rule", "good", "bad"),
    [
        ({"type": "number"}, 1.5, "1.5"),
        ({"type": "boolean"}, False, 0),
        ({"type": "null"}, None, 0),
        ({"format": "uuid"}, "6a2f41a3-c54c-fce8-32d2-0324e1c32e22", "6a2f"),
        ({"format": "date"}, "2026-12-17", "17.12.2026"),
        ({"format": "date_time"}, "2026-12-17T10:00:00+03:00", "yesterday"),
        ({"format": "uri"}, "https://example.com/x", "example.com"),
        ({"enum": ["a", 1]}, 1, "b"),
        ({"max": 3}, "abc", "abcd"),
    ],
)
async def test_validator_rules(rule: dict[str, Any], good: Any, bad: Any) -> None:
    outputs = await validate([{"v": good}, {"v": bad}], {"field": "v", **rule})
    assert outputs["valid"] == [{"v": good}]
    assert len(outputs["invalid"]) == 1


def test_validator_checks_ranges() -> None:
    config = DataValidatorConfig.model_validate({"rules": [{"field": "a", "min": 5, "max": 1}]})
    assert [i.code for i in DataValidatorNode(config).validate()] == ["config.invalid_range"]
