"""Store planned work-order transfers between plants."""

import sqlalchemy as sa
from alembic import op

revision = "0018_stage_transfers"
down_revision = "0017_erp_split_lots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("work_orders", sa.Column("stage_transfers", sa.JSON(none_as_null=True), nullable=True))


def downgrade() -> None:
    op.drop_column("work_orders", "stage_transfers")
