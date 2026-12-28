"""Response bodies of the dashboard endpoints."""

import datetime as dt
import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from flowcore.modules.executions.models import TriggerType
from flowcore.modules.executions.state import ExecutionStatus


class WorkflowCounts(BaseModel):
    total: int
    active: int = Field(description="Started by their triggers")


class ExecutionCounts(BaseModel):
    """Executions created in the period, by where they stand now."""

    total: int
    succeeded: int
    failed: int
    cancelled: int
    unfinished: int
    success_rate: float | None = Field(
        description="succeeded / (succeeded + failed); null if neither happened"
    )
    average_seconds: float | None = Field(description="Run time of succeeded executions")


class DayCounts(BaseModel):
    date: dt.date
    succeeded: int
    failed: int


class OverviewOut(BaseModel):
    days: int
    workflows: WorkflowCounts
    executions: ExecutionCounts
    daily: list[DayCounts] = Field(description="Every day of the period, oldest first")


class ExecutionActivity(BaseModel):
    kind: Literal["execution"] = "execution"
    at: dt.datetime
    workflow_id: uuid.UUID
    workflow_name: str
    actor: str | None
    execution_id: uuid.UUID
    status: ExecutionStatus
    trigger_type: TriggerType


class VersionActivity(BaseModel):
    kind: Literal["version"] = "version"
    at: dt.datetime
    workflow_id: uuid.UUID
    workflow_name: str
    actor: str | None
    number: int


ActivityOut = Annotated[ExecutionActivity | VersionActivity, Field(discriminator="kind")]
