"""JSON Parser: turns a JSON text field into data, or data into JSON text.

``parse`` reads the string at ``field`` (an HTTP body that was not served as JSON, a
message from a queue) and writes the value to ``target``. ``stringify`` does the
opposite. ``on_error`` decides what happens to an item whose field cannot be converted.
"""

import json
from copy import deepcopy
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from flowcore.modules.nodes.base import (
    ErrorKind,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeError,
    NodeResult,
)
from flowcore.modules.nodes.paths import MISSING, FieldPath, get_path, set_path


class JsonParseConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["parse", "stringify"] = "parse"
    field: FieldPath = "body"
    target: FieldPath | None = Field(default=None, description="Defaults to field")
    on_error: Literal["fail", "skip", "keep"] = Field(
        default="fail",
        description="fail the node, skip (drop) the item or keep it unchanged",
    )
    max_length: int = Field(default=1_000_000, ge=1, le=10_000_000, description="Characters")


def _no_constants(name: str) -> Any:
    # NaN and Infinity are not JSON and could not be stored.
    raise ValueError(f"{name} is not valid JSON")


class JsonParseNode(Node[JsonParseConfig]):
    type = "data.json_parse"
    category = NodeCategory.DATA
    title = "JSON Parser"
    description = "Parses a JSON text field into data, or turns data into JSON text."
    config_model = JsonParseConfig
    default_timeout_seconds = 10

    def convert(self, value: Any) -> Any:
        """The converted value; raises ``ValueError`` with a readable message."""
        config = self.config
        if value is MISSING:
            raise ValueError(f"field {config.field!r} is missing")
        if config.mode == "stringify":
            text = json.dumps(value, ensure_ascii=False, allow_nan=False)
            if len(text) > config.max_length:
                raise ValueError(f"JSON text is longer than {config.max_length} characters")
            return text
        if not isinstance(value, str):
            raise ValueError(f"field {config.field!r} is not a string")
        if len(value) > config.max_length:
            raise ValueError(
                f"field {config.field!r} is longer than {config.max_length} characters"
            )
        try:
            return json.loads(value, parse_constant=_no_constants)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSON in {config.field!r}: {exc}") from exc

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        config = self.config
        output: list[Item] = []
        failed = 0
        for index, item in enumerate(items):
            try:
                value = self.convert(get_path(item, config.field))
                result = deepcopy(item)
                set_path(result, config.target or config.field, value)
            except ValueError as exc:
                if config.on_error == "fail":
                    raise NodeError(f"Item {index}: {exc}", kind=ErrorKind.USER) from exc
                failed += 1
                if config.on_error == "keep":
                    output.append(item)
                continue
            output.append(result)
        return NodeResult.main(output, failed=failed)
