"""Approval: pauses the execution until a person approves or rejects.

The node only describes the question. The engine records it, frees the worker and, once
it is answered, sends the items on to the ``approved`` or ``rejected`` port.
"""

from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field

from flowcore.modules.nodes.base import (
    ApprovalRequest,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeResult,
    TimeoutPolicy,
    Wait,
)

APPROVED_PORT = "approved"
REJECTED_PORT = "rejected"


class ApprovalConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200, description="What is being approved")
    message: str = Field(
        default="", max_length=5000, description="Details the approver needs to decide"
    )
    timeout_minutes: float | None = Field(
        default=None, gt=0, le=43_200, description="Wait at most this long; empty means no limit"
    )
    on_timeout: TimeoutPolicy = Field(
        default="fail", description="What happens when nobody decides in time"
    )


class ApprovalNode(Node[ApprovalConfig]):
    type = "logic.approval"
    category = NodeCategory.LOGIC
    title = "Approval"
    description = (
        "Waits for a person to approve or reject. A rejection fails the execution "
        "unless the 'rejected' port is connected."
    )
    config_model = ApprovalConfig
    output_ports = (APPROVED_PORT, REJECTED_PORT)
    default_timeout_seconds = 10
    can_wait = True

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        config = self.config
        until = None
        if config.timeout_minutes is not None:
            until = datetime.now(UTC) + timedelta(minutes=config.timeout_minutes)
        request = ApprovalRequest(
            title=config.title, message=config.message, on_timeout=config.on_timeout
        )
        return NodeResult(outputs={}, wait=Wait(until=until, approval=request))
