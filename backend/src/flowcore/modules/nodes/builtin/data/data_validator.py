"""Data Validator: checks every item against field rules and routes it.

Valid items go to ``valid`` unchanged; invalid ones go to ``invalid`` with the list of
problems under ``errors_field``, so a workflow can report or repair them.

There is deliberately no free regular expression rule: Python's ``re`` can take
exponential time on some patterns, and a regex runs without yielding, so the node's
timeout could not stop it and the whole worker would hang. ``format`` covers the common
cases with checks that run in linear time.
"""

import uuid
from copy import deepcopy
from datetime import date, datetime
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
from flowcore.modules.nodes.paths import MISSING, FieldPath, get_path, set_path

VALID_PORT = "valid"
INVALID_PORT = "invalid"

FieldType = Literal["string", "number", "integer", "boolean", "object", "array", "null"]
Format = Literal["email", "uri", "uuid", "date", "date_time"]

_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "number": (int, float),
    "integer": (int,),
    "boolean": (bool,),
    "object": (dict,),
    "array": (list,),
    "null": (type(None),),
}


class FieldRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: FieldPath
    required: bool = True
    type: FieldType | None = None
    min: float | None = Field(default=None, description="Lowest number, or shortest length")
    max: float | None = Field(default=None, description="Highest number, or longest length")
    format: Format | None = None
    enum: list[Any] | None = Field(default=None, min_length=1, max_length=500)


class DataValidatorConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rules: list[FieldRule] = Field(min_length=1, max_length=100)
    errors_field: FieldPath = "_errors"


def _is_type(value: Any, expected: str) -> bool:
    if isinstance(value, bool):
        return expected == "boolean"  # True is an int in Python, not a number in JSON
    return isinstance(value, _TYPES[expected])


def _has_format(value: str, expected: str) -> bool:
    try:
        match expected:
            case "email":
                local, _, domain = value.rpartition("@")
                return (
                    len(value) <= 320
                    and bool(local)
                    and "." in domain.strip(".")
                    and not any(c.isspace() for c in value)
                )
            case "uri":
                scheme, _, rest = value.partition("://")
                return scheme.isalpha() and bool(rest) and not any(c.isspace() for c in value)
            case "uuid":
                uuid.UUID(value)
            case "date":
                date.fromisoformat(value)
            case "date_time":
                datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def check(rule: FieldRule, value: Any) -> list[str]:
    """Problems of one value, as messages."""
    if value is MISSING:
        return ["is required"] if rule.required else []
    if rule.type is not None and not _is_type(value, rule.type):
        return [f"must be of type {rule.type}"]
    problems = []
    measured = len(value) if isinstance(value, str | list | dict) else value
    if isinstance(measured, int | float) and not isinstance(measured, bool):
        what = "length" if measured is not value else "value"
        if rule.min is not None and measured < rule.min:
            problems.append(f"{what} must be at least {rule.min:g}")
        if rule.max is not None and measured > rule.max:
            problems.append(f"{what} must be at most {rule.max:g}")
    if rule.format is not None and not (isinstance(value, str) and _has_format(value, rule.format)):
        problems.append(f"must be a valid {rule.format}")
    if rule.enum is not None and value not in rule.enum:
        problems.append("must be one of the allowed values")
    return problems


class DataValidatorNode(Node[DataValidatorConfig]):
    type = "data.validate"
    category = NodeCategory.DATA
    title = "Data Validator"
    description = "Sends items that pass the field rules to 'valid', the rest to 'invalid'."
    config_model = DataValidatorConfig
    output_ports = (VALID_PORT, INVALID_PORT)
    default_timeout_seconds = 10

    def validate(self) -> list[ValidationIssue]:
        issues = []
        for index, rule in enumerate(self.config.rules):
            if rule.min is not None and rule.max is not None and rule.min > rule.max:
                issues.append(
                    ValidationIssue(
                        "config.invalid_range", "min is above max", ("rules", index, "min")
                    )
                )
        return issues

    def errors(self, item: Item) -> list[dict[str, str]]:
        return [
            {"field": rule.field, "message": message}
            for rule in self.config.rules
            for message in check(rule, get_path(item, rule.field))
        ]

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        outputs: dict[str, list[Item]] = {VALID_PORT: [], INVALID_PORT: []}
        for item in items:
            errors = self.errors(item)
            if not errors:
                outputs[VALID_PORT].append(item)
                continue
            invalid = deepcopy(item)
            set_path(invalid, self.config.errors_field, errors)
            outputs[INVALID_PORT].append(invalid)
        return NodeResult(
            outputs=outputs,
            metadata={"valid": len(outputs[VALID_PORT]), "invalid": len(outputs[INVALID_PORT])},
        )
