"""If/Else: routes each item to the ``true`` or ``false`` port.

Conditions are structured (field, operator, value) rather than free text, so they are
safe to evaluate and can be checked before the workflow runs. Values may later hold
``{{ }}`` expressions, which the engine resolves before the node executes (ADR-0008).
"""

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from flowcore.modules.nodes.base import (
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeResult,
    ValidationIssue,
)
from flowcore.modules.nodes.paths import MISSING, get_path

TRUE_PORT = "true"
FALSE_PORT = "false"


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


class IfElseConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conditions: list[Condition] = Field(min_length=1, max_length=20)
    combine: Literal["all", "any"] = "all"


def _compare(actual: Any, operator: Operator, expected: Any) -> bool:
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


class IfElseNode(Node[IfElseConfig]):
    type = "logic.if"
    category = NodeCategory.LOGIC
    title = "If / Else"
    description = "Sends each item to 'true' or 'false' depending on its conditions."
    config_model = IfElseConfig
    output_ports = (TRUE_PORT, FALSE_PORT)
    default_timeout_seconds = 10

    def validate(self) -> list[ValidationIssue]:
        issues = []
        for index, condition in enumerate(self.config.conditions):
            if condition.operator not in _UNARY and condition.value is None:
                issues.append(
                    ValidationIssue(
                        code="config.value_required",
                        message=f"Operator {condition.operator} needs a value",
                        path=("conditions", index, "value"),
                    )
                )
            if condition.operator is Operator.CONTAINS and isinstance(condition.value, dict):
                issues.append(
                    ValidationIssue(
                        code="config.invalid_value",
                        message="contains expects a string, number or boolean",
                        path=("conditions", index, "value"),
                    )
                )
        return issues

    def matches(self, item: Item) -> bool:
        results = (
            _compare(get_path(item, c.field), c.operator, c.value) for c in self.config.conditions
        )
        return all(results) if self.config.combine == "all" else any(results)

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        outputs: dict[str, list[Item]] = {TRUE_PORT: [], FALSE_PORT: []}
        for item in items:
            outputs[TRUE_PORT if self.matches(item) else FALSE_PORT].append(item)
        return NodeResult(
            outputs=outputs,
            metadata={"true": len(outputs[TRUE_PORT]), "false": len(outputs[FALSE_PORT])},
        )
