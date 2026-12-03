"""Preserve source work orders and their replacement lot audit."""

import sqlalchemy as sa
from alembic import op

revision = "0024_work_order_lot_splits"
down_revision = "0023_schedule_dispatch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("work_orders", sa.Column("lot_split_superseded_at", sa.DateTime(timezone=True)))
    op.create_table(
        "work_order_lot_splits",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("source_order_number", sa.String(40), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("plan", sa.JSON(), nullable=False),
    )
    op.create_index("ix_work_order_lot_splits_source_order_number", "work_order_lot_splits", ["source_order_number"])


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM work_order_lot_splits LIMIT 1")).scalar():
        raise RuntimeError("Downgrade requires a backup restore after an operator splits work orders")
    op.drop_table("work_order_lot_splits")
    with op.batch_alter_table("work_orders") as batch:
        batch.drop_column("lot_split_superseded_at")
