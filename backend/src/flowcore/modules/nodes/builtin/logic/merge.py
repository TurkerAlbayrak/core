"""Merge: joins the items of two branches, arriving on input ports ``a`` and ``b``.

The engine runs a Merge only after every incoming branch has finished or was skipped
(docs/architecture/04-execution-engine.md), so a skipped branch is an empty input.

- ``append``: the items of ``a``, then those of ``b``.
- ``by_index``: the n-th items of both sides combined into one; when one side is longer,
  its extra items pass through unchanged.
- ``by_key``: items whose ``key`` field is equal are combined, like a database join:
  ``inner`` keeps only matched pairs, ``left`` also keeps unmatched items of ``a``.

When both sides have the same field, the value from ``b`` wins.
"""

import json
from itertools import zip_longest
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from flowcore.modules.nodes.base import (
    ErrorKind,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeError,
    NodeResult,
    ValidationIssue,
)
from flowcore.modules.nodes.paths import MISSING, get_path

INPUT_A = "a"
INPUT_B = "b"

FieldPath = Annotated[str, StringConstraints(pattern=r"^[^.]+(\.[^.]+)*$", max_length=200)]


class MergeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["append", "by_index", "by_key"] = "append"
    key: FieldPath | None = Field(default=None, description="Field compared in by_key mode")
    join: Literal["inner", "left"] = "inner"


def _key(value: Any) -> str:
    # JSON text makes objects and lists usable as keys and keeps 1 and "1" apart.
    return json.dumps(value, sort_keys=True)


class MergeNode(Node[MergeConfig]):
    type = "logic.merge"
    category = NodeCategory.LOGIC
    title = "Merge"
    description = "Joins the items of two branches by appending, position or a key."
    config_model = MergeConfig
    input_ports = (INPUT_A, INPUT_B)
    default_timeout_seconds = 10

    def validate(self) -> list[ValidationIssue]:
        if self.config.mode == "by_key" and self.config.key is None:
            return [
                ValidationIssue(
                    code="config.value_required",
                    message="by_key mode needs a key",
                    path=("key",),
                )
            ]
        return []

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        a = list(ctx.inputs.get(INPUT_A, []))
        b = list(ctx.inputs.get(INPUT_B, []))
        match self.config.mode:
            case "append":
                merged = a + b
            case "by_index":
                merged = [{**(left or {}), **(right or {})} for left, right in zip_longest(a, b)]
            case "by_key":
                if self.config.key is None:  # refused by validate() before the run
                    raise NodeError("by_key mode needs a key", kind=ErrorKind.USER)
                merged = self._join(a, b, self.config.key)
        return NodeResult.main(merged, a=len(a), b=len(b))

    def _join(self, a: list[Item], b: list[Item], key: str) -> list[Item]:
        by_key: dict[str, list[Item]] = {}
        for right in b:
            value = get_path(right, key)
            if value is not MISSING:
                by_key.setdefault(_key(value), []).append(right)
        merged: list[Item] = []
        for left in a:
            value = get_path(left, key)
            matches = by_key.get(_key(value), []) if value is not MISSING else []
            if matches:
                merged.extend({**left, **right} for right in matches)
            elif self.config.join == "left":
                merged.append(left)
        return merged
