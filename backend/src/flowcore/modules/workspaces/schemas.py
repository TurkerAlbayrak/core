"""Request and response bodies of the workspace, member and API key endpoints."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    field_validator,
)

from flowcore.modules.workspaces.models import WorkspaceRole

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9](?:[a-z0-9-]{0,48}[a-z0-9])?$")]
ConcurrencyLimit = Annotated[int, Field(ge=1, le=1000)]
# Keys act for automation; ownership always stays with a person.
ApiKeyRole = Literal["admin", "editor", "viewer", "approver"]


class WorkspaceCreate(BaseModel):
    name: Name
    slug: Slug | None = Field(default=None, description="Generated from the name when omitted")


class WorkspaceUpdate(BaseModel):
    name: Name | None = None
    concurrency_limit: ConcurrencyLimit | None = None


class WorkspaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    concurrency_limit: int
    created_at: datetime


class MembershipOut(BaseModel):
    """A workspace together with the caller's role in it."""

    workspace: WorkspaceOut
    role: WorkspaceRole


class MeOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    memberships: list[MembershipOut]


class MemberCreate(BaseModel):
    email: EmailStr
    role: WorkspaceRole


class MemberUpdate(BaseModel):
    role: WorkspaceRole


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    display_name: str
    role: WorkspaceRole
    joined_at: datetime


class ApiKeyCreate(BaseModel):
    name: Name
    role: ApiKeyRole = "editor"
    expires_at: AwareDatetime | None = None

    @field_validator("expires_at")
    @classmethod
    def _in_the_future(cls, value: datetime | None) -> datetime | None:
        if value is not None and value <= datetime.now(UTC):
            raise ValueError("must be in the future")
        return value


class ApiKeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    prefix: str
    role: WorkspaceRole
    created_by: uuid.UUID | None
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiKeyCreated(ApiKeyOut):
    key: str = Field(description="The full key. Shown only once; store it securely.")
