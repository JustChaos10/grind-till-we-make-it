"""Store immutable dispatch manifests and execution receipts."""

import sqlalchemy as sa
from alembic import op

revision = "0023_schedule_dispatch"
down_revision = "0022_quality_inspections"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "schedule_dispatches",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "schedule_version_id", sa.String(80), sa.ForeignKey("schedule_versions.id", ondelete="RESTRICT"),
            nullable=False, unique=True,
        ),
        sa.Column("source", sa.String(80), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("planning_origin", sa.DateTime(timezone=True), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=False),
    )
    op.create_table(
        "schedule_execution_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "dispatch_id", sa.Integer(), sa.ForeignKey("schedule_dispatches.id", ondelete="RESTRICT"), nullable=False,
        ),
        sa.Column("event_id", sa.String(120), nullable=False),
        sa.Column("operation_id", sa.String(80), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("dispatch_id", "event_id", name="uq_schedule_execution_dispatch_event"),
        sa.CheckConstraint(
            "status IN ('IN_PROGRESS', 'COMPLETED', 'CANCELED')", name="ck_schedule_execution_status",
        ),
    )
    op.create_index("ix_schedule_execution_operation", "schedule_execution_events", ["dispatch_id", "operation_id", "id"])


def downgrade() -> None:
    op.drop_table("schedule_execution_events")
    op.drop_table("schedule_dispatches")
