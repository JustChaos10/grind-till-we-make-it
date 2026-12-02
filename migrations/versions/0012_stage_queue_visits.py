"""Persist observed stage queue visits."""

from alembic import op
import sqlalchemy as sa

revision = "0012_stage_queue_visits"
down_revision = "0011_order_queue_entry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "stage_queue_visits",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("source", sa.String(80), nullable=False),
        sa.Column("visit_id", sa.String(120), nullable=False),
        sa.Column("work_order_id", sa.String(80), sa.ForeignKey("work_orders.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("entered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("exited_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("source", "visit_id", name="uq_stage_queue_visit_source_id"),
        sa.CheckConstraint("entered_at <= exited_at", name="ck_stage_queue_visit_time_order"),
    )
    op.create_index("ix_stage_queue_visit_order_time", "stage_queue_visits", ["work_order_id", "entered_at", "id"])


def downgrade() -> None:
    op.drop_index("ix_stage_queue_visit_order_time", table_name="stage_queue_visits")
    op.drop_table("stage_queue_visits")
