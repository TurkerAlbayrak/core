"""Request and response bodies of the execution endpoints."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from flowcore.modules.executions.models import TriggerType
from flowcore.modules.executions.state import ExecutionStatus, NodeRunStatus


class ExecuteRequest(BaseModel):
    input: dict[str, Any] = Field(
        default_factory=dict, description="Payload; the trigger receives it as its only item"
    )


class ExecutionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workflow_id: uuid.UUID
    workflow_version_id: uuid.UUID
    status: ExecutionStatus
    trigger_type: TriggerType
    input: dict[str, Any]
    error: dict[str, Any] | None
    created_by: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class NodeRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    node_id: str
    attempt: int
    status: NodeRunStatus
    error: dict[str, Any] | None
    worker_id: str | None
    scheduled_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None


class NodeRunDetailOut(NodeRunOut):
    input: dict[str, Any] | None = Field(description="Items received and the resolved config")
    output: dict[str, Any] | None = Field(description="Items per output port and metadata")
