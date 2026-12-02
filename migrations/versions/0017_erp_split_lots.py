"""Keep the source ERP order number on generated lots."""

import sqlalchemy as sa
from alembic import op

revision = "0017_erp_split_lots"
down_revision = "0016_factory_snapshots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("work_orders", sa.Column("source_order_number", sa.String(40), nullable=True))
    op.create_index("ix_work_orders_source_order_number", "work_orders", ["source_order_number"])


def downgrade() -> None:
    op.drop_index("ix_work_orders_source_order_number", table_name="work_orders")
    op.drop_column("work_orders", "source_order_number")
