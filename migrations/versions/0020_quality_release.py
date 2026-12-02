"""Record the ERP evidence for work-order quality releases."""

import sqlalchemy as sa
from alembic import op

revision = "0020_quality_release"
down_revision = "0019_import_actor"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("work_orders", sa.Column("quality_hold_since", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "quality_releases",
        sa.Column("order_id", sa.String(80), sa.ForeignKey("work_orders.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("import_batch_id", sa.String(80), sa.ForeignKey("import_batches.id", ondelete="RESTRICT"),
                  primary_key=True),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resulting_status", sa.String(24), nullable=False),
    )
    op.create_index("ix_quality_releases_order_time", "quality_releases", ["order_id", "released_at"])


def downgrade() -> None:
    op.drop_index("ix_quality_releases_order_time", table_name="quality_releases")
    op.drop_table("quality_releases")
    op.drop_column("work_orders", "quality_hold_since")
