"""Add planning origin timestamps and append-only production events.

Revision ID: 0005_production_event_ledger
Revises: 0004_work_order_plant
Create Date: 2026-12-07
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_production_event_ledger"
down_revision: Union[str, None] = "0004_work_order_plant"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("schedule_versions", sa.Column("planning_origin_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "production_events",
        sa.Column("id", sa.String(length=80), primary_key=True),
        sa.Column("source", sa.String(length=80), nullable=False),
        sa.Column("external_event_id", sa.String(length=128), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("work_order_id", sa.String(length=80), sa.ForeignKey("work_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("resource_id", sa.String(length=80), sa.ForeignKey("resources.id", ondelete="SET NULL"), nullable=True),
        sa.Column("lot_id", sa.String(length=100), nullable=True),
        sa.Column("batch_id", sa.String(length=100), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=True),
        sa.Column("readings", sa.JSON(), nullable=False),
        sa.UniqueConstraint("source", "external_event_id", name="uq_production_event_source_external_id"),
    )
    op.create_index("ix_production_events_work_order_id", "production_events", ["work_order_id"])
    op.create_index("ix_production_events_stage", "production_events", ["stage"])
    op.create_index("ix_production_events_event_type", "production_events", ["event_type"])
    op.create_index("ix_production_events_event_at", "production_events", ["event_at"])
    op.create_index("ix_production_events_lot_id", "production_events", ["lot_id"])
    op.create_index("ix_production_events_batch_id", "production_events", ["batch_id"])
    op.create_index("ix_production_events_work_order_time", "production_events", ["work_order_id", "event_at"])


def downgrade() -> None:
    op.drop_index("ix_production_events_work_order_time", table_name="production_events")
    op.drop_index("ix_production_events_batch_id", table_name="production_events")
    op.drop_index("ix_production_events_lot_id", table_name="production_events")
    op.drop_index("ix_production_events_event_at", table_name="production_events")
    op.drop_index("ix_production_events_event_type", table_name="production_events")
    op.drop_index("ix_production_events_stage", table_name="production_events")
    op.drop_index("ix_production_events_work_order_id", table_name="production_events")
    op.drop_table("production_events")
    op.drop_column("schedule_versions", "planning_origin_at")
