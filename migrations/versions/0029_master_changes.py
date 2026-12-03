"""Audit controlled changes to factory master data."""

import sqlalchemy as sa
from alembic import op

revision = "0029_master_changes"
down_revision = "0028_quality_transfer"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "factory_master_changes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("subject_id", sa.String(80), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change", sa.JSON(), nullable=False),
    )
    op.create_index("ix_factory_master_change_subject", "factory_master_changes", ["kind", "subject_id", "id"])


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM factory_master_changes LIMIT 1")).scalar():
        raise RuntimeError("Downgrade requires a backup restore after changing master data")
    op.drop_table("factory_master_changes")
