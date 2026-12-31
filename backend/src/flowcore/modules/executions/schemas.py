"""Request and response bodies of the execution endpoints."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

from flowcore.modules.executions.data import contains_nul
from flowcore.modules.executions.diff import Part
from flowcore.modules.executions.models import DeadLetterReason, DeadLetterStatus, TriggerType
from flowcore.modules.executions.state import ExecutionStatus, NodeRunStatus
from flowcore.modules.workflows.models import WorkflowEnv


class ExecuteRequest(BaseModel):
    input: dict[str, Any] = Field(
        default_factory=dict, description="Payload; the trigger receives it as its only item"
    )
    env: WorkflowEnv | None = Field(default=None, description="Run this environment's version")
    version_id: uuid.UUID | None = Field(
        default=None, description="Run this version, e.g. of a branch; not together with ``env``"
    )

    @model_validator(mode="after")
    def _one_choice(self) -> "ExecuteRequest":
        if self.env is not None and self.version_id is not None:
            raise ValueError("Give either env or version_id, not both")
        return self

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


class ReplayRequest(BaseModel):
    node_id: str = Field(
        min_length=1,
        max_length=64,
        description="Runs again with everything downstream; the trigger runs the whole workflow",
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
    parent_execution_id: uuid.UUID | None = Field(description="The execution this one replays")
    replay_from_node: str | None
    created_by: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class ExecutionListOut(ExecutionOut):
    workflow_name: str


class NodeRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    node_id: str
    attempt: int
    status: NodeRunStatus
    error: dict[str, Any] | None
    reused: bool = Field(description="Copied from the replayed execution; its times are too")
    worker_id: str | None
    scheduled_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    resume_at: datetime | None = Field(description="When a waiting node goes on by itself")


class NodeRunDetailOut(NodeRunOut):
    input: dict[str, Any] | None = Field(description="Items received and the resolved config")
    output: dict[str, Any] | None = Field(description="Items per output port and metadata")


class NodeSideOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: NodeRunStatus
    attempt: int
    reused: bool
    started_at: datetime | None = Field(exclude=True)
    finished_at: datetime | None = Field(exclude=True)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def duration_seconds(self) -> float | None:
        if self.started_at is None or self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()


class NodeDiffOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    node_id: str
    left: NodeSideOut | None = Field(description="Latest attempt; null if the node has no run")
    right: NodeSideOut | None
    changed: list[Part]


class ExecutionDiffOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    left: ExecutionOut
    right: ExecutionOut
    nodes: list[NodeDiffOut]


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
