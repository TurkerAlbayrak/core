"""Request and response bodies of the workflow endpoints."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from flowcore.modules.nodes.base import ValidationIssue
from flowcore.modules.workflows.diff import Change, NodeField
from flowcore.modules.workflows.models import WorkflowEnv

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Description = Annotated[str, StringConstraints(max_length=2000)]
VersionMessage = Annotated[str, StringConstraints(max_length=500)]
# Part of URLs; ``#`` and spaces would make "dev #3" ambiguous.
BranchName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9._-]{0,49}$")]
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


class VersionCreate(BaseModel):
    definition: Definition
    branch: BranchName = "main"
    message: VersionMessage = ""
    base_version_id: uuid.UUID | None = Field(
        default=None,
        description="Version the edit started from; a newer version on the branch answers 409",
    )


class BranchCreate(BaseModel):
    name: BranchName
    from_version_id: uuid.UUID | None = Field(
        default=None, description="Version to start from; the active version by default"
    )
    message: VersionMessage = Field(default="", description="Note for the branch's first version")


class BranchOut(BaseModel):
    name: str
    head: VersionSummaryOut = Field(description="Newest version of the branch")


class RollbackRequest(BaseModel):
    version_id: uuid.UUID = Field(description="Version to restore, of any branch")
    branch: BranchName = Field(default="main", description="Branch that receives it")
    message: VersionMessage = ""
    base_version_id: uuid.UUID | None = Field(
        default=None, description="Newest version you know; a newer one on the branch answers 409"
    )


class EnvironmentAssign(BaseModel):
    version_id: uuid.UUID


class EnvironmentOut(BaseModel):
    env: WorkflowEnv
    version: VersionSummaryOut | None
    updated_by: uuid.UUID | None = None
    updated_at: datetime | None = None


class NodeChangeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    node_id: str
    change: Change
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    changed: list[NodeField] = Field(description="What differs in a changed node")


class EdgeChangeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    change: Change
    source: str
    source_port: str
    target: str
    target_port: str


class VersionDiffOut(BaseModel):
    left: VersionSummaryOut
    right: VersionSummaryOut
    nodes: list[NodeChangeOut]
    edges: list[EdgeChangeOut]
    layout_changed: bool = Field(description="Positions in the editor differ")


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
