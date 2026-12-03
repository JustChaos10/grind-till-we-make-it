"""Keep the approved cross-plant route change and administrator."""

import sqlalchemy as sa
from alembic import op

revision = "0026_work_order_transfers"
down_revision = "0025_schedule_expiration"
branch_labels = None
depends_on = None

TABLE = "work_order_transfer_changes"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("order_id", sa.String(80), sa.ForeignKey("work_orders.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("plan", sa.JSON(), nullable=False),
    )
    op.create_index(f"ix_{TABLE}_order_id", TABLE, ["order_id"])


def downgrade() -> None:
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).scalar():
        raise RuntimeError("Downgrade requires a backup restore after a work order route changes")
    op.drop_table(TABLE)
