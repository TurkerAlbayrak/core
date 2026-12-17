"""If/Else: routes each item to the ``true`` or ``false`` port (conditions in conditions.py)."""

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

TRUE_PORT = "true"
FALSE_PORT = "false"


class IfElseConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conditions: list[Condition] = Field(min_length=1, max_length=20)
    combine: Combine = "all"


class IfElseNode(Node[IfElseConfig]):
    type = "logic.if"
    category = NodeCategory.LOGIC
    title = "If / Else"
    description = "Sends each item to 'true' or 'false' depending on its conditions."
    config_model = IfElseConfig
    output_ports = (TRUE_PORT, FALSE_PORT)
    default_timeout_seconds = 10

    def validate(self) -> list[ValidationIssue]:
        return condition_issues(self.config.conditions)

    def matches(self, item: Item) -> bool:
        return matches(item, self.config.conditions, self.config.combine)

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        outputs: dict[str, list[Item]] = {TRUE_PORT: [], FALSE_PORT: []}
        for item in items:
            outputs[TRUE_PORT if self.matches(item) else FALSE_PORT].append(item)
        return NodeResult(
            outputs=outputs,
            metadata={"true": len(outputs[TRUE_PORT]), "false": len(outputs[FALSE_PORT])},
        )
