"""Filter: keeps the items that match its conditions and drops the rest."""

from pydantic import BaseModel, ConfigDict, Field

from flowcore.modules.nodes.base import (
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeResult,
    ValidationIssue,
)
from flowcore.modules.nodes.builtin.logic.conditions import (
    Combine,
    Condition,
    condition_issues,
    matches,
)


class FilterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conditions: list[Condition] = Field(min_length=1, max_length=20)
    combine: Combine = "all"


class FilterNode(Node[FilterConfig]):
    type = "logic.filter"
    category = NodeCategory.LOGIC
    title = "Filter"
    description = "Keeps only the items that match its conditions."
    config_model = FilterConfig
    default_timeout_seconds = 10

    def validate(self) -> list[ValidationIssue]:
        return condition_issues(self.config.conditions)

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        kept = [
            item for item in items if matches(item, self.config.conditions, self.config.combine)
        ]
        return NodeResult.main(kept, kept=len(kept), dropped=len(items) - len(kept))
