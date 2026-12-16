"""Workspace (tenant) and membership tables."""

import uuid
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
    # Stored as text with a CHECK constraint: adding a role needs no enum type migration.
    role: Mapped[WorkspaceRole] = mapped_column(
        Enum(
            WorkspaceRole,
            name="role",
            native_enum=False,
            create_constraint=True,
            length=16,
            values_callable=lambda roles: [role.value for role in roles],
        )
    )
