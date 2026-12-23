from datetime import datetime
from typing import Any

import pytest

from flowcore.modules.expressions import (
    ExpressionError,
    evaluate,
    find_templates,
    parse,
    render,
    render_string,
)

SCOPE: dict[str, Any] = {
    "node": {
        "fetch": {"output": {"status": 200, "tags": ["a", "b"], "name": "Ada"}},
        "empty": {"output": None},
    },
    "input": {"items": [{"total": 40}, {"total": 60}], "item": {"total": 40}},
    "execution": {"id": "exec-1"},
}


def run(source: str) -> Any:
    return evaluate(parse(source), SCOPE)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("$node.fetch.output.status", 200),
        ("$input.items.1.total", 60),
        ("$input.items[5].total", None),
        ("$node.empty.output.anything", None),
        ("$node.fetch.output.tags.x", None),
        ("$node.fetch.output.status.x", None),
        ("$node.fetch.output.status == 200", True),
        ("$node.fetch.output.status != 200", False),
        ("$input.item.total < 50", True),
        ("$input.item.total <= 40", True),
        ("$input.item.total > 40.5", False),
        ("$input.item.total >= 40", True),
        ("$node.fetch.output.name < 'B'", True),
        ("$node.missing == null", True),
        ("true and $input.item.total > 10 and $node.fetch.output.name", True),
        ("false or null or 0", False),
        ("not $node.missing", True),
        ("len($node.fetch.output.tags)", 2),
        ("len('abc')", 3),
        ("len($input.item)", 1),
        ("lower($node.fetch.output.name)", "ada"),
        ("upper('ada')", "ADA"),
    ],
)
def test_evaluates(source: str, expected: Any) -> None:
    assert run(source) == expected


def test_now_is_an_iso_timestamp() -> None:
    assert datetime.fromisoformat(run("now()")).tzinfo is not None


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("$secrets.key", "Unknown variable \\$secrets"),
        ("$input.item < 'x'", "Cannot compare dict and str"),
        ("true > 0", "Cannot compare bool and int"),
        ("len(5)", "len\\(\\) does not accept int"),
        ("lower()", "lower\\(\\) does not accept no arguments"),
        ("now(1)", "now\\(\\) does not accept int"),
    ],
)
def test_runtime_errors(source: str, message: str) -> None:
    with pytest.raises(ExpressionError, match=message):
        run(source)


def test_single_expression_keeps_its_type() -> None:
    assert render_string("{{ $input.item }}", SCOPE) == {"total": 40}
    assert render_string("  {{ $node.fetch.output.status }}\n", SCOPE) == 200
    assert render_string("{{ $node.missing }}", SCOPE) is None


def test_mixed_text_is_interpolated() -> None:
    text = (
        "status={{ $node.fetch.output.status }} ok={{ true }} none={{ null }} "
        "tags={{ $node.fetch.output.tags }} name={{ $node.fetch.output.name }}"
    )

    assert render_string(text, SCOPE) == 'status=200 ok=true none= tags=["a","b"] name=Ada'
    assert render_string("{{ 1 }}{{ 2 }}", SCOPE) == "12"


def test_render_walks_json_without_modifying_it() -> None:
    config = {
        "url": "https://x/{{ $execution.id }}",
        "body": {"total": "{{ $input.item.total }}", "list": ["{{ 1 }}", 2, None]},
        "plain": "no braces",
    }

    rendered = render(config, SCOPE)

    assert rendered == {
        "url": "https://x/exec-1",
        "body": {"total": 40, "list": [1, 2, None]},
        "plain": "no braces",
    }
    assert config["body"]["total"] == "{{ $input.item.total }}"  # type: ignore[index]


def test_unclosed_braces_are_plain_text() -> None:
    assert render("{{ not closed", SCOPE) == "{{ not closed"


def test_find_templates_reports_paths() -> None:
    config = {"a": "{{ $x }} and {{ $y }}", "b": [1, {"c": "{{$z}}"}], "d": "plain"}

    assert list(find_templates(config, ("config",))) == [
        (("config", "a"), " $x "),
        (("config", "a"), " $y "),
        (("config", "b", 1, "c"), "$z"),
    ]
