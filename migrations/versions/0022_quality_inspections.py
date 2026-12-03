"""Store inspection evidence and link it to local release approvals."""

import sqlalchemy as sa
from alembic import op

revision = "0022_quality_inspections"
down_revision = "0021_continuous_furnace"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "quality_inspections",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("order_id", sa.String(80), sa.ForeignKey("work_orders.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("hold_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("inspected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("reference", sa.String(120), nullable=False),
        sa.Column("release_batch_id", sa.String(80), sa.ForeignKey("import_batches.id", ondelete="RESTRICT")),
    )
    op.create_index("ix_quality_inspections_order_id", "quality_inspections", ["order_id"])


def downgrade() -> None:
    op.drop_index("ix_quality_inspections_order_id", table_name="quality_inspections")
    op.drop_table("quality_inspections")
