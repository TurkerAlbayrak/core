"""Index for counting a workspace's executions of a period.

Revision ID: 5b7e2d90c1af
Revises: c41f0a7d9e36
Create Date: 2026-12-28 11:05:37.204816

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5b7e2d90c1af"
down_revision: str | Sequence[str] | None = "c41f0a7d9e36"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_index(
        "ix_executions_workspace_id_created_at",
        "executions",
        ["workspace_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_executions_workspace_id_created_at", table_name="executions")
