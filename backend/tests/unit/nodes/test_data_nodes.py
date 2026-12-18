"""JSON Parser and CSV Parser."""

from typing import Any

import pytest

from flowcore.modules.nodes.base import ErrorKind, Item, NodeContext, NodeError
from flowcore.modules.nodes.builtin.data.csv_parse import CsvParseConfig, CsvParseNode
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
