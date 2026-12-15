"""Execution and node run tables.

An execution runs one immutable workflow version. Each attempt of each node is its own
``node_runs`` row with the input it actually received and the output it produced, so a
run can be inspected and replayed later. Execution history is never deleted.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from flowcore.core.db import Base, TimestampMixin, UUIDPrimaryKeyMixin
from flowcore.modules.executions.state import ExecutionStatus, NodeRunStatus


class TriggerType(StrEnum):
    MANUAL = "manual"
    WEBHOOK = "webhook"
    SCHEDULE = "schedule"
    EVENT = "event"
    REPLAY = "replay"


def _text_enum[E: StrEnum](enum: type[E], name: str) -> Enum:
    # Text with a CHECK constraint: adding a value needs no enum type migration.
    return Enum(
        enum,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=16,
        values_callable=lambda members: [member.value for member in members],
    )


class Execution(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "executions"
    __table_args__ = (
        # UUIDv7 ids are time-ordered: these indexes serve newest-first listings.
        Index("ix_executions_workspace_id_id", "workspace_id", "id"),
        Index("ix_executions_workflow_id_id", "workflow_id", "id"),
        # NULL keys never collide, so only executions that send a key are deduplicated.
        UniqueConstraint("workspace_id", "idempotency_key"),
        # The version must belong to the workflow the execution is listed under.
        ForeignKeyConstraint(
            ["workflow_version_id", "workflow_id"],
            ["workflow_versions.id", "workflow_versions.workflow_id"],
        ),
        CheckConstraint("priority BETWEEN 0 AND 9", name="priority_range"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"))
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id"))
    workflow_version_id: Mapped[uuid.UUID]
    status: Mapped[ExecutionStatus] = mapped_column(
        _text_enum(ExecutionStatus, "execution_status"), default=ExecutionStatus.PENDING
    )
    trigger_type: Mapped[TriggerType] = mapped_column(_text_enum(TriggerType, "trigger_type"))
    idempotency_key: Mapped[str | None] = mapped_column(default=None)
    input: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    parent_execution_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("executions.id"), default=None
    )
    replay_from_node: Mapped[str | None] = mapped_column(default=None)
    priority: Mapped[int] = mapped_column(default=0, server_default="0")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    started_at: Mapped[datetime | None] = mapped_column(default=None)
    finished_at: Mapped[datetime | None] = mapped_column(default=None)


class NodeRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One attempt of one node. A retry is a new row with ``attempt + 1``."""

    __tablename__ = "node_runs"
    __table_args__ = (
        # Also the idempotency key for results: a duplicate delivery finds the same row.
        UniqueConstraint("execution_id", "node_id", "attempt"),
        CheckConstraint("attempt > 0", name="attempt_positive"),
    )

    execution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("executions.id", ondelete="CASCADE"))
    node_id: Mapped[str]
    attempt: Mapped[int] = mapped_column(default=1)
    status: Mapped[NodeRunStatus] = mapped_column(
        _text_enum(NodeRunStatus, "node_run_status"), default=NodeRunStatus.PENDING
    )
    input: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    worker_id: Mapped[str | None] = mapped_column(default=None)
    scheduled_at: Mapped[datetime | None] = mapped_column(default=None)
    started_at: Mapped[datetime | None] = mapped_column(default=None)
    finished_at: Mapped[datetime | None] = mapped_column(default=None)
    handled_at: Mapped[datetime | None] = mapped_column(default=None)
