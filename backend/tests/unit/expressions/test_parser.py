import pytest

from flowcore.modules.expressions import ExpressionError, node_references, parse, variables
from flowcore.modules.expressions.parser import (
    MAX_DEPTH,
    MAX_LENGTH,
    BoolOp,
    Call,
    Compare,
    Literal,
    Not,
    Path,
)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("42", Literal(42)),
        ("-1.5", Literal(-1.5)),
        ('"a \\"b\\""', Literal('a "b"')),
        ("'it\\'s'", Literal("it's")),
        ("'say \"hi\"'", Literal('say "hi"')),
        ("true", Literal(True)),
        ("null", Literal(None)),
        ("$input", Path("input", ())),
        ("$node.fetch.output.status", Path("node", ("fetch", "output", "status"))),
        ("$input.items[0]['first name']", Path("input", ("items", 0, "first name"))),
        ("$input.items.0.1.x", Path("input", ("items", 0, 1, "x"))),
        ("$x == 1", Compare("==", Path("x", ()), Literal(1))),
        ("$x >= 'b'", Compare(">=", Path("x", ()), Literal("b"))),
        ("len($x)", Call("len", (Path("x", ()),))),
        ("now()", Call("now", ())),
        ("not not true", Not(Not(Literal(True)))),
    ],
)
def test_parses(source: str, expected: object) -> None:
    assert parse(source) == expected


def test_and_binds_tighter_than_or() -> None:
    assert parse("$a or $b and not $c") == BoolOp(
        "or", (Path("a", ()), BoolOp("and", (Path("b", ()), Not(Path("c", ())))))
    )


def test_parentheses_group() -> None:
    assert parse("($a or $b) and $c") == BoolOp(
        "and", (BoolOp("or", (Path("a", ()), Path("b", ()))), Path("c", ()))
    )


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("", "empty"),
        ("   ", "empty"),
        ("$a +", "Unexpected character '\\+'"),
        ("__import__('os')", "unknown function '__import__'"),
        ("$a.__class__.mro", None),  # parses: names are only ever dictionary keys
        ("$a == ", "expected a value, found end of expression"),
        ("$a $b", "expected end of expression, found '\\$b'"),
        ("($a", "expected '\\)'"),
        ("$a.", "expected a field name or index"),
        ("$a.-1", "expected a field name or index"),
        ("$a[$b]", "expected an index or a quoted key"),
        ("$a['x'", "expected '\\]'"),
        ("len($a", "expected '\\)'"),
        ("len $a", "expected '\\('"),
        ("lower('a', 'b'", "expected '\\)'"),
        ("$a == 1 == 2", "expected end of expression"),
        ("'\\q'", "Invalid string literal"),
        ("x", "unknown function 'x'"),
    ],
)
def test_rejects(source: str, message: str | None) -> None:
    if message is None:
        assert parse(source) == Path("a", ("__class__", "mro"))
        return
    with pytest.raises(ExpressionError, match=message):
        parse(source)


def test_length_and_depth_are_bounded() -> None:
    with pytest.raises(ExpressionError, match="longer than"):
        parse("1" * (MAX_LENGTH + 1))
    with pytest.raises(ExpressionError, match="nested too deeply"):
        parse("(" * (MAX_DEPTH + 1) + "1" + ")" * (MAX_DEPTH + 1))
    with pytest.raises(ExpressionError, match="nested too deeply"):
        parse("not " * (MAX_DEPTH + 1) + "true")


def test_node_references() -> None:
    expr = parse("$node.a.output == len($node.b.items) or not ($node.c and $input.x) or 1")

    assert node_references(expr) == {"a", "b", "c"}
    assert node_references(parse("$node")) == set()
    assert node_references(parse("$node[0]")) == set()


def test_variables() -> None:
    expr = parse("$node.a == len($inptu.items) or not ($execution.id and $node.b) or 1")

    assert variables(expr) == {"node", "inptu", "execution"}
    assert variables(parse("'$input' == 1")) == set()
