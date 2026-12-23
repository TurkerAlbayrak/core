"""Event trigger: starts the workflow when its event is published over HTTP."""

from pydantic import BaseModel, ConfigDict, Field

from flowcore.modules.nodes.base import Item, Node, NodeCategory, NodeContext, NodeResult

EVENT_NAME_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,99}$"


class EventTriggerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: str = Field(
        pattern=EVENT_NAME_PATTERN,
        description="Name the workflow listens to, e.g. order.created",
        examples=["order.created"],
    )


class EventTriggerNode(Node[EventTriggerConfig]):
    type = "trigger.event"
    category = NodeCategory.TRIGGER
    title = "Event Trigger"
    description = (
        "Starts the workflow when its event is published to "
        "POST /api/v1/workspaces/{ws}/events/{event}; passes the event payload on."
    )
    config_model = EventTriggerConfig
    input_ports = ()
    default_timeout_seconds = 5

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        # ``items`` is the published payload, or nothing for an empty one.
        return NodeResult.main(items or [{}], event=self.config.event)
