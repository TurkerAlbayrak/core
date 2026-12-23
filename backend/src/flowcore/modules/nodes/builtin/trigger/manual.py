"""Manual trigger: starts a workflow from the UI or the API."""

from copy import deepcopy
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from flowcore.modules.nodes.base import Item, Node, NodeCategory, NodeContext, NodeResult


class ManualTriggerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sample_items: list[dict[str, Any]] = Field(
        default_factory=list,
        max_length=100,
        description="Items used when the run is started without a payload (e.g. from the UI)",
    )


class ManualTriggerNode(Node[ManualTriggerConfig]):
    type = "trigger.manual"
    category = NodeCategory.TRIGGER
    title = "Manual Trigger"
    description = "Starts the workflow on demand; passes the run payload on as items."
    config_model = ManualTriggerConfig
    input_ports = ()
    default_timeout_seconds = 5

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        # ``items`` is the payload the run was started with.
        if items:
            return NodeResult.main(items, source="payload")
        if self.config.sample_items:
            return NodeResult.main(deepcopy(self.config.sample_items), source="sample")
        return NodeResult.main([{}], source="empty")
