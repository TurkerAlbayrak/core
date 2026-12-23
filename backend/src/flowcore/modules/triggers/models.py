"""What starts a workflow without a person: schedules and webhooks (03-er.md)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from flowcore.core.db import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Schedule(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Runs a workflow whenever its cron expression fires, in its time zone."""

    __tablename__ = "schedules"
    __table_args__ = (
        # The scheduler's scan: enabled schedules that are due.
        Index("ix_schedules_due", "next_run_at", postgresql_where=text("enabled")),
        Index("ix_schedules_workflow_id_id", "workflow_id", "id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"))
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id"))
    cron: Mapped[str]
    timezone: Mapped[str] = mapped_column(default="UTC", server_default="UTC")
    # The run payload; the scheduled time is added as ``scheduled_at``.
    input: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    enabled: Mapped[bool] = mapped_column(default=True, server_default="true")
    next_run_at: Mapped[datetime]
    last_run_at: Mapped[datetime | None] = mapped_column(default=None)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )


class Webhook(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Starts a workflow when a signed request reaches ``POST /hooks/{path_token}``.

    The caller signs the body with ``secret`` (HMAC-SHA256). The secret is kept as is,
    since checking a signature needs it; it is shown to the user only when created and
    is encrypted together with the other credentials on day 21.
    """

    __tablename__ = "webhooks"
    __table_args__ = (Index("ix_webhooks_workflow_id_id", "workflow_id", "id"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"))
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id"))
    path_token: Mapped[str] = mapped_column(unique=True)
    secret: Mapped[str]
    enabled: Mapped[bool] = mapped_column(default=True, server_default="true")
    last_triggered_at: Mapped[datetime | None] = mapped_column(default=None)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
