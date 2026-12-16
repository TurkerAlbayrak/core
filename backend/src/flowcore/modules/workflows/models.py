"""Workflow and immutable workflow version tables (ADR-0005)."""

import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from flowcore.core.db import (
    Base,
    CreatedAtMixin,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)


class Workflow(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "workflows"
    # UUIDv7 ids are time-ordered, so (workspace_id, id) also serves newest-first listing.
    __table_args__ = (
        Index("ix_workflows_workspace_id_id", "workspace_id", "id"),
        # The active version must belong to this workflow. Circular with
        # workflow_versions.workflow_id, so the FK is added after both tables exist.
        # MATCH SIMPLE (the default) skips the check while active_version_id is NULL.
        ForeignKeyConstraint(
            ["active_version_id", "id"],
            ["workflow_versions.id", "workflow_versions.workflow_id"],
            use_alter=True,
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"))
    name: Mapped[str]
    description: Mapped[str] = mapped_column(default="", server_default="")
    active_version_id: Mapped[uuid.UUID | None]
    is_active: Mapped[bool] = mapped_column(default=False, server_default="false")


class WorkflowVersion(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """A snapshot of a workflow definition. Rows are never updated (enforced by a trigger)."""

    __tablename__ = "workflow_versions"
    __table_args__ = (
        UniqueConstraint("workflow_id", "branch", "number"),
        # Target of the composite FKs that keep version references inside one workflow.
        UniqueConstraint("workflow_id", "id"),
        # A parent version must belong to the same workflow; NULL means no parent.
        ForeignKeyConstraint(
            ["parent_version_id", "workflow_id"],
            ["workflow_versions.id", "workflow_versions.workflow_id"],
        ),
        CheckConstraint("number > 0", name="number_positive"),
    )

    workflow_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"), index=True
    )
    number: Mapped[int]
    branch: Mapped[str] = mapped_column(default="main", server_default="main")
    parent_version_id: Mapped[uuid.UUID | None]
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB)
    checksum: Mapped[str]
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    message: Mapped[str] = mapped_column(default="", server_default="")
