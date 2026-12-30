"""Wait: passes its items on after a while. No worker is held in the meantime."""

from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from flowcore.modules.nodes.base import (
    MAIN_PORT,
    ErrorKind,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeError,
    NodeResult,
    ValidationIssue,
    Wait,
)

MAX_WAIT = timedelta(days=30)


class WaitConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: float = Field(gt=0, le=MAX_WAIT.total_seconds(), description="How long to wait")
    unit: Literal["seconds", "minutes", "hours", "days"] = "minutes"

    @property
    def duration(self) -> timedelta:
        return timedelta(**{self.unit: self.amount})


class WaitNode(Node[WaitConfig]):
    type = "logic.wait"
    category = NodeCategory.LOGIC
    title = "Wait"
    description = "Passes its items on after the given time (at most 30 days)."
    config_model = WaitConfig
    default_timeout_seconds = 10
    can_wait = True

    def validate(self) -> list[ValidationIssue]:
        if self.config.duration <= MAX_WAIT:
            return []
        message = f"Cannot wait longer than {MAX_WAIT.days} days"
        return [ValidationIssue("config.wait_too_long", message, ("amount",))]

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        for issue in self.validate():  # an expression may have produced the amount
            raise NodeError(issue.message, kind=ErrorKind.USER)
        until = datetime.now(UTC) + self.config.duration
        return NodeResult(
            outputs={MAIN_PORT: items},
            metadata={"until": until.isoformat()},
            wait=Wait(until=until),
        )
