"""Request and response bodies of the execution endpoints."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from flowcore.modules.executions.data import contains_nul
from flowcore.modules.executions.models import DeadLetterReason, DeadLetterStatus, TriggerType
from flowcore.modules.executions.state import ExecutionStatus, NodeRunStatus


class ExecuteRequest(BaseModel):
    input: dict[str, Any] = Field(
        default_factory=dict, description="Payload; the trigger receives it as its only item"
    )

    @field_validator("input")
    @classmethod
    def _storable(cls, value: dict[str, Any]) -> dict[str, Any]:
        # Valid JSON, but PostgreSQL jsonb refuses it: without this check, a 500.
        if contains_nul(value):
            raise ValueError("Input must not contain NUL characters (\\u0000)")
        return value


class RetryRequest(BaseModel):
    nodes: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(
        default_factory=list,
        max_length=500,
        description=(
            "Nodes to run again even if they succeeded, with everything downstream of them. "
            "Nodes that did not succeed always run again."
        ),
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


class DeadLetterOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    execution_id: uuid.UUID
    node_id: str
    attempt: int = Field(description="The attempt that failed last")
    reason: DeadLetterReason
    status: DeadLetterStatus
    error: dict[str, Any]
    attempts: list[dict[str, Any]] = Field(
        description="Every attempt of the node: attempt, status, error, worker_id, finished_at"
    )
    worker_id: str | None
    created_at: datetime
    resolved_at: datetime | None
