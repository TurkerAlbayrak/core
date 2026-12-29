"""Mark node runs a replay copied from its source execution.

Revision ID: 2d9f4c6a81be
Revises: 5b7e2d90c1af
Create Date: 2026-12-29 10:12:44.518203

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "2d9f4c6a81be"
down_revision: str | Sequence[str] | None = "5b7e2d90c1af"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "node_runs",
        sa.Column("reused", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("node_runs", "reused")
