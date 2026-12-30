"""Request and response bodies of the approval endpoints."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from flowcore.modules.executions.data import contains_nul
from flowcore.modules.executions.models import ApprovalStatus
from flowcore.modules.nodes.base import TimeoutPolicy


class DecisionRequest(BaseModel):
    comment: str | None = Field(default=None, max_length=2000)

    @field_validator("comment")
    @classmethod
    def _storable(cls, value: str | None) -> str | None:
        if contains_nul(value):
            raise ValueError("Comment must not contain NUL characters (\\u0000)")
        return (value or "").strip() or None


class ApprovalOut(BaseModel):
    id: uuid.UUID
    execution_id: uuid.UUID
    workflow_id: uuid.UUID
    workflow_name: str
    node_id: str
    attempt: int
    status: ApprovalStatus
    title: str
    message: str
    expires_at: datetime | None
    on_timeout: TimeoutPolicy = Field(description="What an approval nobody decides counts as")
    decided_by: uuid.UUID | None
    decided_by_name: str | None = Field(description="Null for an API key or a timeout")
    comment: str | None
    created_at: datetime
    decided_at: datetime | None
