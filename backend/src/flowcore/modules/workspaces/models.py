"""Workspace (tenant), membership and API key tables."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, Enum, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column

from flowcore.core.db import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin


class WorkspaceRole(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    EDITOR = "editor"
    VIEWER = "viewer"
    APPROVER = "approver"


def _role_type() -> Enum:
    # Stored as text with a CHECK constraint: adding a role needs no enum type migration.
    return Enum(
        WorkspaceRole,
        name="role",
        native_enum=False,
        create_constraint=True,
        length=16,
        values_callable=lambda roles: [role.value for role in roles],
    )


class Workspace(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "workspaces"
    __table_args__ = (CheckConstraint("concurrency_limit > 0", name="concurrency_limit_positive"),)

    name: Mapped[str]
    slug: Mapped[str] = mapped_column(unique=True)
    concurrency_limit: Mapped[int] = mapped_column(default=10, server_default="10")


class WorkspaceMember(TimestampMixin, Base):
    __tablename__ = "workspace_members"
    # The primary key serves lookups by workspace; this one serves "my workspaces".
    __table_args__ = (Index("ix_workspace_members_user_id", "user_id"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[WorkspaceRole] = mapped_column(_role_type())


class ApiKey(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Workspace-scoped key for automation: ``fc_<prefix>_<secret>``.

    The public ``prefix`` finds the row; only the SHA-256 hash of the full key is stored,
    so the key is shown once at creation and cannot be recovered. A key acts with its own
    role, never ``owner``.
    """

    __tablename__ = "api_keys"
    __table_args__ = (CheckConstraint("role <> 'owner'", name="role_not_owner"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    # Keys outlive the member who created them; the audit trail keeps the null.
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    name: Mapped[str]
    prefix: Mapped[str] = mapped_column(unique=True)
    key_hash: Mapped[str]
    role: Mapped[WorkspaceRole] = mapped_column(_role_type())
    expires_at: Mapped[datetime | None] = mapped_column(default=None)
    last_used_at: Mapped[datetime | None] = mapped_column(default=None)
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)
