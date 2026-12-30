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
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from flowcore.core.db import Base, TimestampMixin, UUIDPrimaryKeyMixin
from flowcore.modules.executions.state import ExecutionStatus, NodeRunStatus
from flowcore.modules.nodes.base import TimeoutPolicy


class TriggerType(StrEnum):
    MANUAL = "manual"
    WEBHOOK = "webhook"
    SCHEDULE = "schedule"
    EVENT = "event"
    REPLAY = "replay"


def _text_enum[E: StrEnum](enum: type[E], name: str, *, length: int = 16) -> Enum:
    # Text with a CHECK constraint: adding a value needs no enum type migration.
    return Enum(
        enum,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=length,
        values_callable=lambda members: [member.value for member in members],
    )


class DeadLetterReason(StrEnum):
    RETRIES_EXHAUSTED = "retries_exhausted"  # a transient error outlasted the retries
    ENGINE_ERROR = "engine_error"  # the engine could not record the node's outcome


class DeadLetterStatus(StrEnum):
    OPEN = "open"
    REQUEUED = "requeued"  # the execution was retried
    CLOSED = "closed"  # dismissed by a user


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"  # nobody decided in time; ``on_timeout`` says what followed
    CANCELLED = "cancelled"  # the execution ended while the approval was pending


class Execution(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "executions"
    __table_args__ = (
        # UUIDv7 ids are time-ordered: these indexes serve newest-first listings.
        Index("ix_executions_workspace_id_id", "workspace_id", "id"),
        Index("ix_executions_workflow_id_id", "workflow_id", "id"),
        # Figures of a period (modules/insights).
        Index("ix_executions_workspace_id_created_at", "workspace_id", "created_at"),
        # NULL keys never collide, so only executions that send a key are deduplicated.
        UniqueConstraint("workspace_id", "idempotency_key"),
        # The version must belong to the workflow the execution is listed under.
        ForeignKeyConstraint(
            ["workflow_version_id", "workflow_id"],
            ["workflow_versions.id", "workflow_versions.workflow_id"],
        ),
        CheckConstraint("priority BETWEEN 0 AND 9", name="priority_range"),
        # The sweep for executions that were never started (sweep.py).
        Index("ix_executions_pending", "created_at", postgresql_where=text("status = 'pending'")),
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
        # The sweep for tasks that never reached the queue (sweep.py).
        Index("ix_node_runs_queued", "scheduled_at", postgresql_where=text("status = 'queued'")),
        # The search for waits that are over (waits.py).
        Index("ix_node_runs_waiting", "resume_at", postgresql_where=text("status = 'waiting'")),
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
    # Copied from the execution a replay started from: the node did not run in this one.
    reused: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    worker_id: Mapped[str | None] = mapped_column(default=None)
    scheduled_at: Mapped[datetime | None] = mapped_column(default=None)
    started_at: Mapped[datetime | None] = mapped_column(default=None)
    finished_at: Mapped[datetime | None] = mapped_column(default=None)
    handled_at: Mapped[datetime | None] = mapped_column(default=None)
    # When a waiting run goes on by itself; NULL if only a decision can end the wait.
    resume_at: Mapped[datetime | None] = mapped_column(default=None)


class DeadLetter(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A node attempt that failed for a reason that may pass, kept for a person to act on.

    Only failures worth trying again land here: a transient error that used up its
    retries (an outage outlasting the backoff) or an engine error. A permanent or user
    error would fail the same way again; the failed execution already records it.
    Requeuing retries the execution (POST /executions/{id}/retry).
    """

    __tablename__ = "dead_letters"
    __table_args__ = (
        Index("ix_dead_letters_workspace_id_status_id", "workspace_id", "status", "id"),
        # One entry per attempt, however often its failure is recorded.
        UniqueConstraint("execution_id", "node_id", "attempt"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"))
    execution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("executions.id", ondelete="CASCADE"))
    node_id: Mapped[str]
    attempt: Mapped[int]
    reason: Mapped[DeadLetterReason] = mapped_column(
        _text_enum(DeadLetterReason, "dead_letter_reason", length=32)
    )
    status: Mapped[DeadLetterStatus] = mapped_column(
        _text_enum(DeadLetterStatus, "dead_letter_status"), default=DeadLetterStatus.OPEN
    )
    error: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Every attempt of the node: number, error, worker and end time.
    attempts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    worker_id: Mapped[str | None] = mapped_column(default=None)
    resolved_at: Mapped[datetime | None] = mapped_column(default=None)


class Approval(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A question an Approval node asked, and its answer. Kept as history once decided."""

    __tablename__ = "approvals"
    __table_args__ = (
        Index("ix_approvals_workspace_id_status_id", "workspace_id", "status", "id"),
        # One question per attempt; a retried node asks again.
        UniqueConstraint("execution_id", "node_id", "attempt"),
        CheckConstraint("on_timeout IN ('fail', 'reject', 'approve')", name="on_timeout"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"))
    execution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("executions.id", ondelete="CASCADE"))
    node_id: Mapped[str]
    attempt: Mapped[int]
    status: Mapped[ApprovalStatus] = mapped_column(
        _text_enum(ApprovalStatus, "approval_status"), default=ApprovalStatus.PENDING
    )
    title: Mapped[str]
    message: Mapped[str]
    expires_at: Mapped[datetime | None] = mapped_column(default=None)
    on_timeout: Mapped[TimeoutPolicy] = mapped_column(Text)
    # NULL while pending, and when an API key or the timeout decided.
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    comment: Mapped[str | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
