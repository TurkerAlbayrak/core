"""Evaluates parsed expressions and resolves ``{{ }}`` templates inside node configs."""

import json
import re
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from typing import Any

from flowcore.modules.expressions.parser import (
    BoolOp,
    Call,
    Compare,
    Expr,
    ExpressionError,
    Literal,
    Not,
    Path,
    parse,
)

TEMPLATE = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
_WHOLE = re.compile(r"\s*\{\{((?:(?!\}\}).)*)\}\}\s*", re.DOTALL)

type Scope = Mapping[str, Any]
"""Values of the variables, keyed by name without ``$`` (``node``, ``input``, …)."""


def _get(value: Any, segment: str | int) -> Any:
    if isinstance(value, Mapping):
        return value.get(str(segment))
    if isinstance(value, list) and isinstance(segment, int) and segment < len(value):
        return value[segment]
    return None


def _ordered(left: Any, right: Any) -> bool:
    def number(x: Any) -> bool:
        return isinstance(x, int | float) and not isinstance(x, bool)

    return (number(left) and number(right)) or (isinstance(left, str) and isinstance(right, str))


def _compare(op: str, left: Any, right: Any) -> bool:
    if op == "==":
        return bool(left == right)
    if op == "!=":
        return bool(left != right)
    if not _ordered(left, right):
        raise ExpressionError(
            f"Cannot compare {type(left).__name__} and {type(right).__name__} with {op!r}"
        )
    match op:
        case "<":
            return bool(left < right)
        case "<=":
            return bool(left <= right)
        case ">":
            return bool(left > right)
        case _:
            return bool(left >= right)


def _call(name: str, args: list[Any]) -> Any:
    match name, args:
        case "len", [str() | list() | dict() as value]:
            return len(value)
        case ("lower", [str() as value]):
            return value.lower()
        case ("upper", [str() as value]):
            return value.upper()
        case "now", []:
            return datetime.now(UTC).isoformat()
    kinds = ", ".join(type(arg).__name__ for arg in args) or "no arguments"
    raise ExpressionError(f"{name}() does not accept {kinds}")


def evaluate(expr: Expr, scope: Scope) -> Any:
    """Compute ``expr``. A path that does not exist evaluates to ``null``."""
    match expr:
        case Literal(value=value):
            return value
        case Path(root=root, segments=segments):
            if root not in scope:
                raise ExpressionError(f"Unknown variable ${root}")
            value = scope[root]
            for segment in segments:
                value = _get(value, segment)
            return value
        case Compare(op=op, left=left, right=right):
            return _compare(op, evaluate(left, scope), evaluate(right, scope))
        case BoolOp(op="and", operands=operands):
            return all(evaluate(operand, scope) for operand in operands)
        case BoolOp(operands=operands):
            return any(evaluate(operand, scope) for operand in operands)
        case Not(operand=operand):
            return not evaluate(operand, scope)
        case Call(name=name, args=args):
            return _call(name, [evaluate(arg, scope) for arg in args])
    raise AssertionError(f"Unknown expression {expr!r}")  # pragma: no cover


def _to_text(value: Any) -> str:
    match value:
        case None:
            return ""
        case bool():
            return "true" if value else "false"
        case str():
            return value
        case dict() | list():
            return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
        case _:
            return str(value)


def render_string(text: str, scope: Scope) -> Any:
    """Resolve the expressions in one string.

    A string that is exactly one expression keeps the value's type (``"{{ $input.item }}"``
    gives an object); otherwise every expression is converted to text and spliced in.
    """
    whole = _WHOLE.fullmatch(text)
    if whole is not None:
        return evaluate(parse(whole.group(1)), scope)
    return TEMPLATE.sub(lambda m: _to_text(evaluate(parse(m.group(1)), scope)), text)


def render(value: Any, scope: Scope) -> Any:
    """Resolve every template inside a JSON value; the input is not modified."""
    match value:
        case str():
            return render_string(value, scope) if "{{" in value else value
        case dict():
            return {key: render(item, scope) for key, item in value.items()}
        case list():
            return [render(item, scope) for item in value]
        case _:
            return value


type JsonPath = tuple[str | int, ...]


def find_templates(value: Any, path: JsonPath = ()) -> Iterator[tuple[JsonPath, str]]:
    """Every ``{{ }}`` expression inside a JSON value, with the path to its string."""
    match value:
        case str():
            for source in TEMPLATE.findall(value):
                yield path, source
        case dict():
            for key, item in value.items():
                yield from find_templates(item, (*path, key))
        case list():
            for i, item in enumerate(value):
                yield from find_templates(item, (*path, i))
