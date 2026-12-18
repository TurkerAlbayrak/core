"""Data Mapper: builds a new item from fields of the input item.

Where Transform edits an item in place, the Mapper describes the output shape: each
``mappings`` entry is "target path ← source path". Fields not mapped are dropped unless
``keep_unmapped`` is set. A missing source takes the target's default, if any, and is
otherwise left out, set to null or fails the node, as ``on_missing`` says.
"""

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


class DataMapperConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mappings: dict[FieldPath, FieldPath] = Field(
        min_length=1, max_length=200, description="Target path → source path"
    )
    defaults: dict[FieldPath, Any] = Field(
        default_factory=dict, description="Target path → value used when the source is missing"
    )
    on_missing: Literal["skip", "null", "fail"] = "skip"
    keep_unmapped: bool = Field(default=False, description="Start from a copy of the input")


class DataMapperNode(Node[DataMapperConfig]):
    type = "data.map"
    category = NodeCategory.DATA
    title = "Data Mapper"
    description = "Builds a new item from fields of each input item."
    config_model = DataMapperConfig
    default_timeout_seconds = 10

    def map(self, item: Item) -> Item:
        """The mapped item; raises ``ValueError`` for a missing source in fail mode."""
        config = self.config
        result: Item = deepcopy(item) if config.keep_unmapped else {}
        for target, source in config.mappings.items():
            value = get_path(item, source)
            if value is MISSING:
                if target in config.defaults:
                    value = config.defaults[target]
                elif config.on_missing == "fail":
                    raise ValueError(f"source field {source!r} is missing")
                elif config.on_missing == "null":
                    value = None
                else:
                    continue
            set_path(result, target, deepcopy(value))
        return result

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        output = []
        for index, item in enumerate(items):
            try:
                output.append(self.map(item))
            except ValueError as exc:
                raise NodeError(f"Item {index}: {exc}", kind=ErrorKind.USER) from exc
        return NodeResult.main(output)
