"""Request and response bodies of the workflow endpoints."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from flowcore.modules.nodes.base import ValidationIssue

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Description = Annotated[str, StringConstraints(max_length=2000)]
VersionMessage = Annotated[str, StringConstraints(max_length=500)]
Definition = Annotated[
    dict[str, Any],
    Field(description="Workflow definition (nodes, edges); see the validate endpoint"),
]


class WorkflowCreate(BaseModel):
    name: Name
    description: Description = ""
    definition: Definition
    message: VersionMessage = Field(default="", description="Note for the first version")


class WorkflowUpdate(BaseModel):
    name: Name | None = None
    description: Description | None = None
    is_active: bool | None = None
    definition: Definition | None = Field(
        default=None, description="Saving a changed definition creates a new version"
    )
    message: VersionMessage = ""
    base_version_id: uuid.UUID | None = Field(
        default=None,
        description="Version the edit started from; a newer active version answers 409",
    )


class WorkflowValidate(BaseModel):
    definition: Any


class IssueOut(BaseModel):
    code: str
    message: str
    path: list[str | int]
    node_id: str | None

    @classmethod
    def from_issue(cls, issue: ValidationIssue) -> "IssueOut":
        return cls(
            code=issue.code, message=issue.message, path=list(issue.path), node_id=issue.node_id
        )


class ValidationOut(BaseModel):
    valid: bool
    issues: list[IssueOut]


class VersionSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    number: int
    branch: str
    parent_version_id: uuid.UUID | None
    checksum: str
    message: str
    created_by: uuid.UUID | None
    created_at: datetime


class VersionOut(VersionSummaryOut):
    definition: dict[str, Any]


class WorkflowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str
    is_active: bool
    active_version_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class WorkflowDetailOut(WorkflowOut):
    active_version: VersionOut | None
