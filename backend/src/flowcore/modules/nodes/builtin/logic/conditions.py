"""Structured conditions shared by the If, Switch and Filter nodes.

A condition is (field, operator, value) rather than free text, so it is safe to evaluate
and can be checked before the workflow runs. Values may hold ``{{ }}`` expressions, which
the engine resolves before the node executes (ADR-0008).
"""

from collections.abc import Sequence
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from flowcore.modules.nodes.base import Item, ValidationIssue
from flowcore.modules.nodes.paths import MISSING, get_path

type Combine = Literal["all", "any"]


class Operator(StrEnum):
    EQ = "eq"
    NE = "ne"
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"
    CONTAINS = "contains"
    EXISTS = "exists"
    NOT_EXISTS = "not_exists"


_UNARY = frozenset({Operator.EXISTS, Operator.NOT_EXISTS})


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str = Field(min_length=1, max_length=200, description="Dotted path, e.g. body.status")
    operator: Operator
    value: Any = None


def compare(actual: Any, operator: Operator, expected: Any) -> bool:
    if operator is Operator.EXISTS:
        return actual is not MISSING
    if operator is Operator.NOT_EXISTS:
        return actual is MISSING
    if actual is MISSING:
        return False
    try:
        match operator:
            case Operator.EQ:
                return bool(actual == expected)
            case Operator.NE:
                return bool(actual != expected)
            case Operator.GT:
                return bool(actual > expected)
            case Operator.GTE:
                return bool(actual >= expected)
            case Operator.LT:
                return bool(actual < expected)
            case Operator.LTE:
                return bool(actual <= expected)
            case Operator.CONTAINS:
                return expected in actual if isinstance(actual, str | list | dict) else False
    except TypeError:
        # Ordering a string against a number is simply false, not an error.
        return False
    return False  # pragma: no cover - every operator is handled above


def matches(item: Item, conditions: Sequence[Condition], combine: Combine) -> bool:
    results = (compare(get_path(item, c.field), c.operator, c.value) for c in conditions)
    return all(results) if combine == "all" else any(results)


def condition_issues(
    conditions: Sequence[Condition], path: tuple[str | int, ...] = ("conditions",)
) -> list[ValidationIssue]:
    """Values missing for binary operators, or of a type the operator cannot use."""
    issues = []
    for index, condition in enumerate(conditions):
        if condition.operator not in _UNARY and condition.value is None:
            issues.append(
                ValidationIssue(
                    code="config.value_required",
                    message=f"Operator {condition.operator} needs a value",
                    path=(*path, index, "value"),
                )
            )
        if condition.operator is Operator.CONTAINS and isinstance(condition.value, dict):
            issues.append(
                ValidationIssue(
                    code="config.invalid_value",
                    message="contains expects a string, number or boolean",
                    path=(*path, index, "value"),
                )
            )
    return issues
