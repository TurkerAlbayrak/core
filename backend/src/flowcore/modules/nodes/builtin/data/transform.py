"""Transform: reshapes every item by renaming, setting, removing or picking fields.

Operations run in a fixed order: ``rename`` → ``set`` → ``remove`` → ``keep``.
"""

from copy import deepcopy
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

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
from flowcore.modules.nodes.paths import MISSING, delete_path, get_path, set_path

FieldPath = Annotated[
    str, StringConstraints(pattern=r"^[^.]+(\.[^.]+)*$", min_length=1, max_length=200)
]


class TransformConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rename: dict[FieldPath, FieldPath] = Field(
        default_factory=dict, description="Old path → new path"
    )
    set: dict[FieldPath, Any] = Field(default_factory=dict, description="Path → value")
    remove: list[FieldPath] = Field(default_factory=list)
    keep: list[FieldPath] | None = Field(
        default=None,
        description=(
            "If given, only these paths are kept (after the other steps). A path cannot "
            "go into a list: keep the whole list instead."
        ),
    )

    @field_validator("keep")
    @classmethod
    def _keep_stays_out_of_lists(cls, keep: list[str] | None) -> list[str] | None:
        # The kept result is built from empty objects, so "orders.0.id" would turn the
        # list into {"orders": {"0": {"id": ...}}}. Which other elements to keep, and
        # where, has no single sensible answer, so such paths are refused.
        for path in keep or []:
            if any(segment.isdigit() for segment in path.split(".")):
                raise ValueError(
                    f"keep path {path!r} indexes into a list; keep the whole list instead"
                )
        return keep


class TransformNode(Node[TransformConfig]):
    type = "data.transform"
    category = NodeCategory.DATA
    title = "Transform"
    description = "Renames, sets, removes or keeps fields on every item."
    config_model = TransformConfig
    default_timeout_seconds = 10

    def validate(self) -> list[ValidationIssue]:
        config = self.config
        if config.rename or config.set or config.remove or config.keep is not None:
            return []
        return [ValidationIssue(code="config.empty", message="Transform has no operations")]

    def apply(self, item: Item) -> Item:
        config = self.config
        result = deepcopy(item)
        for old, new in config.rename.items():
            value = get_path(result, old)
            if value is not MISSING:
                delete_path(result, old)
                set_path(result, new, value)
        for path, value in config.set.items():
            set_path(result, path, deepcopy(value))
        for path in config.remove:
            delete_path(result, path)
        if config.keep is not None:
            kept: Item = {}
            for path in config.keep:
                value = get_path(result, path)
                if value is not MISSING:
                    set_path(kept, path, value)
            result = kept
        return result

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        try:
            return NodeResult.main([self.apply(item) for item in items])
        except ValueError as exc:
            raise NodeError(str(exc), kind=ErrorKind.USER) from exc
