"""Partial indexes for finding committed work that never reached the queue.

Revision ID: c41f0a7d9e36
Revises: 8c65d8af1a1e
Create Date: 2026-12-23 20:40:12.518043

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c41f0a7d9e36"
down_revision: str | Sequence[str] | None = "8c65d8af1a1e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_index(
        "ix_executions_pending",
        "executions",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "ix_node_runs_queued",
        "node_runs",
        ["scheduled_at"],
        unique=False,
        postgresql_where=sa.text("status = 'queued'"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_node_runs_queued", table_name="node_runs")
    op.drop_index("ix_executions_pending", table_name="executions")
