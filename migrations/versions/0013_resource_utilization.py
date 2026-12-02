"""Persist calendar and telemetry evidence for measured utilization."""

from alembic import op
import sqlalchemy as sa

revision = "0013_resource_utilization"
down_revision = "0012_stage_queue_visits"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "resource_utilization_windows",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("source", sa.String(80), nullable=False),
        sa.Column("window_id", sa.String(120), nullable=False),
        sa.Column("resource_id", sa.String(80), sa.ForeignKey("resources.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("calendar_reference", sa.String(120), nullable=False),
        sa.Column("coverage_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("coverage_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("scheduled_windows", sa.JSON(), nullable=False),
        sa.Column("running_windows", sa.JSON(), nullable=False),
        sa.UniqueConstraint("source", "window_id", name="uq_resource_utilization_source_window"),
        sa.CheckConstraint("coverage_start < coverage_end", name="ck_resource_utilization_coverage_order"),
    )
    op.create_index(
        "ix_resource_utilization_resource_time", "resource_utilization_windows", ["resource_id", "coverage_start", "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_resource_utilization_resource_time", table_name="resource_utilization_windows")
    op.drop_table("resource_utilization_windows")
