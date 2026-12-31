"""Workflow environments.

Revision ID: c3d81f6e0a95
Revises: 8e3b5a1f7c24
Create Date: 2026-12-31 09:32:18.640215

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3d81f6e0a95"
down_revision: str | Sequence[str] | None = "8e3b5a1f7c24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "workflow_environments",
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column(
            "env",
            sa.Enum(
                "development",
                "staging",
                "production",
                name="env",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_workflow_environments_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["version_id", "workflow_id"],
            ["workflow_versions.id", "workflow_versions.workflow_id"],
            name=op.f("fk_workflow_environments_version_id_workflow_versions"),
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"],
            ["workflows.id"],
            name=op.f("fk_workflow_environments_workflow_id_workflows"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("workflow_id", "env", name=op.f("pk_workflow_environments")),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("workflow_environments")
