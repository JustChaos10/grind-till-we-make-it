"""Track new schedule archive and restore actions."""

from alembic import op
import sqlalchemy as sa

revision = "0014_schedule_lifecycle"
down_revision = "0013_resource_utilization"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "schedule_lifecycle_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("schedule_version_id", sa.String(80), sa.ForeignKey("schedule_versions.id", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("retention_cutoff", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "(source = 'manual' AND action IN ('archive', 'restore') AND retention_cutoff IS NULL)"
            " OR (source = 'retention' AND action = 'archive' AND retention_cutoff IS NOT NULL)",
            name="ck_schedule_lifecycle_events_action_source",
        ),
    )
    op.create_index(
        "ix_schedule_lifecycle_events_version_id", "schedule_lifecycle_events", ["schedule_version_id", "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_schedule_lifecycle_events_version_id", table_name="schedule_lifecycle_events")
    op.drop_table("schedule_lifecycle_events")
