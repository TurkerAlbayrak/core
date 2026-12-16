"""Tokenizer and recursive-descent parser for the expression language (ADR-0008).

Grammar::

    expr     := or_expr
    or_expr  := and_expr ("or" and_expr)*
    and_expr := not_expr ("and" not_expr)*
    not_expr := "not" not_expr | compare
    compare  := primary (("==" | "!=" | "<" | "<=" | ">" | ">=") primary)?
    primary  := literal | path | call | "(" expr ")"
    path     := VARIABLE ("." NAME | "." INTEGER | "[" (INTEGER | STRING) "]")*
    call     := NAME "(" [expr ("," expr)*] ")"
    literal  := NUMBER | STRING | "true" | "false" | "null"

Variables start with ``$`` (``$node``, ``$input``, ``$execution``). There is no attribute
access on Python objects, no arithmetic and no way to define anything: an expression can
only read the data it is given and call the functions in the allow-list.
"""

import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

MAX_LENGTH = 1000
MAX_DEPTH = 32

FUNCTIONS = frozenset({"len", "lower", "upper", "now"})
COMPARISONS = frozenset({"==", "!=", "<", "<=", ">", ">="})
_KEYWORDS = {"true": True, "false": False, "null": None}


class ExpressionError(ValueError):
    """A syntax error, or a value that cannot be computed."""


# --- AST -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Literal:
    value: Any


@dataclass(frozen=True, slots=True)
class Path:
    root: str  # without the "$"
    segments: tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class Compare:
    op: str
    left: "Expr"
    right: "Expr"


@dataclass(frozen=True, slots=True)
class BoolOp:
    op: str  # "and" | "or"
    operands: tuple["Expr", ...]


@dataclass(frozen=True, slots=True)
class Not:
    operand: "Expr"


@dataclass(frozen=True, slots=True)
class Call:
    name: str
    args: tuple["Expr", ...]


type Expr = Literal | Path | Compare | BoolOp | Not | Call


# --- Tokens --------------------------------------------------------------------------------

_TOKEN = re.compile(
    r"""
    (?P<space>\s+)
  | (?P<number>-?\d+(?:\.\d+)?(?![A-Za-z_]))
  | (?P<string>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
  | (?P<variable>\$[A-Za-z_][A-Za-z0-9_]*)
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>==|!=|<=|>=|<|>)
  | (?P<punct>[.,()\[\]])
    """,
    re.VERBOSE,
)


@dataclass(frozen=True, slots=True)
class Token:
    kind: str
    text: str
    position: int


def _string_value(text: str) -> str:
    if text[0] == "'":  # reuse JSON escapes for single-quoted strings too
        text = '"' + text[1:-1].replace("\\'", "'").replace('"', '\\"') + '"'
    try:
        value: str = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ExpressionError(f"Invalid string literal {text}") from exc
    return value


def tokenize(source: str) -> list[Token]:
    tokens: list[Token] = []
    position = 0
    while position < len(source):
        match = _TOKEN.match(source, position)
        if match is None:
            raise ExpressionError(f"Unexpected character {source[position]!r} at {position}")
        kind = str(match.lastgroup)  # every alternative is a named group
        if kind != "space":
            tokens.append(Token(kind, match.group(), position))
        position = match.end()
    tokens.append(Token("end", "", position))
    return tokens


# --- Parser --------------------------------------------------------------------------------


class _Parser:
    def __init__(self, source: str) -> None:
        self.tokens = tokenize(source)
        self.index = 0
        self.depth = 0

    @property
    def current(self) -> Token:
        return self.tokens[self.index]

    def advance(self) -> Token:
        token = self.current
        self.index += 1
        return token

    def accept(self, text: str) -> bool:
        if self.current.text == text and self.current.kind in {"op", "punct", "name"}:
            self.index += 1
            return True
        return False

    def expect(self, text: str) -> None:
        if not self.accept(text):
            self.fail(f"expected {text!r}")

    def fail(self, message: str) -> None:
        token = self.current
        found = "end of expression" if token.kind == "end" else repr(token.text)
        raise ExpressionError(f"{message}, found {found} at {token.position}")

    def parse(self) -> Expr:
        expr = self.expression()
        if self.current.kind != "end":
            self.fail("expected end of expression")
        return expr

    @contextmanager
    def nested(self) -> Iterator[None]:
        """Bound recursion, so hostile input fails cleanly instead of overflowing the stack."""
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise ExpressionError("Expression is nested too deeply")
        try:
            yield
        finally:
            self.depth -= 1

    def expression(self) -> Expr:
        with self.nested():
            return self.bool_op("or", self.and_expr)

    def and_expr(self) -> Expr:
        return self.bool_op("and", self.not_expr)

    def bool_op(self, op: str, operand: Callable[[], Expr]) -> Expr:
        operands = [operand()]
        while self.accept(op):
            operands.append(operand())
        return operands[0] if len(operands) == 1 else BoolOp(op, tuple(operands))

    def not_expr(self) -> Expr:
        if self.accept("not"):
            with self.nested():
                return Not(self.not_expr())
        return self.compare()

    def compare(self) -> Expr:
        left = self.primary()
        if self.current.kind == "op":
            op = self.advance().text
            return Compare(op, left, self.primary())
        return left

    def primary(self) -> Expr:
        token = self.current
        if token.kind == "number":
            self.advance()
            return Literal(float(token.text) if "." in token.text else int(token.text))
        if token.kind == "string":
            self.advance()
            return Literal(_string_value(token.text))
        if token.kind == "variable":
            self.advance()
            return self.path(token.text[1:])
        if token.kind == "name":
            if token.text in _KEYWORDS:
                self.advance()
                return Literal(_KEYWORDS[token.text])
            return self.call()
        if self.accept("("):
            expr = self.expression()
            self.expect(")")
            return expr
        self.fail("expected a value")
        raise AssertionError  # pragma: no cover - fail() always raises

    def path(self, root: str) -> Path:
        segments: list[str | int] = []
        while True:
            if self.accept("."):
                token = self.advance()
                if token.kind == "name":
                    segments.append(token.text)
                elif token.kind == "number" and token.text.replace(".", "").isdigit():
                    # ".0.1" is tokenized as the number "0.1": two list indexes.
                    segments.extend(int(part) for part in token.text.split("."))
                else:
                    self.index -= 1
                    self.fail("expected a field name or index after '.'")
            elif self.accept("["):
                token = self.advance()
                if token.kind == "number" and token.text.isdigit():
                    segments.append(int(token.text))
                elif token.kind == "string":
                    segments.append(_string_value(token.text))
                else:
                    self.index -= 1
                    self.fail("expected an index or a quoted key inside '[ ]'")
                self.expect("]")
            else:
                return Path(root, tuple(segments))

    def call(self) -> Call:
        name = self.advance().text
        if name not in FUNCTIONS:
            self.index -= 1
            self.fail(f"unknown function {name!r} (available: {', '.join(sorted(FUNCTIONS))})")
        self.expect("(")
        args: list[Expr] = []
        if not self.accept(")"):
            args.append(self.expression())
            while self.accept(","):
                args.append(self.expression())
            self.expect(")")
        return Call(name, tuple(args))


@lru_cache(maxsize=1024)
def parse(source: str) -> Expr:
    """Parse one expression (the text between ``{{`` and ``}}``)."""
    if len(source) > MAX_LENGTH:
        raise ExpressionError(f"Expression is longer than {MAX_LENGTH} characters")
    if not source.strip():
        raise ExpressionError("Expression is empty")
    return _Parser(source).parse()


def paths(expr: Expr) -> Iterator[Path]:
    """Every variable path an expression reads."""
    match expr:
        case Path():
            yield expr
        case Compare(left=left, right=right):
            yield from paths(left)
            yield from paths(right)
        case BoolOp(operands=operands) | Call(args=operands):
            for operand in operands:
                yield from paths(operand)
        case Not(operand=operand):
            yield from paths(operand)
        case _:
            pass


def node_references(expr: Expr) -> set[str]:
    """Ids of the nodes an expression reads through ``$node.<id>``."""
    return {
        path.segments[0]
        for path in paths(expr)
        if path.root == "node" and path.segments and isinstance(path.segments[0], str)
    }


def variables(expr: Expr) -> set[str]:
    """Names of the ``$`` variables an expression reads, without the ``$``."""
    return {path.root for path in paths(expr)}
