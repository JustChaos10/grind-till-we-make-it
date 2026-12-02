"""Record factory-published schedules for comparison with saved optimized runs."""

import sqlalchemy as sa
from alembic import op

revision = "0008_published_schedules"
down_revision = "0007_schedule_provenance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "published_schedules",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("input_snapshot_id", sa.String(71), nullable=False),
        sa.Column("source_system", sa.String(100), nullable=False),
        sa.Column("source_revision", sa.String(160), nullable=False),
        sa.Column("planning_origin", sa.String(40), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("operations", sa.JSON(), nullable=False),
        sa.UniqueConstraint("input_snapshot_id", "source_system", "source_revision",
                            name="uq_published_schedules_source"),
    )
    op.create_index("ix_published_schedules_input_snapshot_id", "published_schedules", ["input_snapshot_id"])


def downgrade() -> None:
    op.drop_index("ix_published_schedules_input_snapshot_id", table_name="published_schedules")
    op.drop_table("published_schedules")
