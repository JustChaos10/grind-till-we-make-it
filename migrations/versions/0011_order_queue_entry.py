"""Store the observed entry time for an order's current stage."""

import sqlalchemy as sa
from alembic import op

revision = "0011_order_queue_entry"
down_revision = "0010_calendar_coverage"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("work_orders", sa.Column("queue_entered_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("work_orders", "queue_entered_at")
