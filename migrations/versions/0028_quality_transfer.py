"""Capture quality-approved transfers and destination receipts."""

import sqlalchemy as sa
from alembic import op

revision = "0028_quality_transfer"
down_revision = "0027_debinding_recipe"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("quality_releases", sa.Column("transfer", sa.JSON(none_as_null=True), nullable=True))
    op.add_column("quality_releases", sa.Column("receipt_recorded_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM quality_releases WHERE transfer IS NOT NULL LIMIT 1")).scalar():
        raise RuntimeError("Downgrade requires a backup restore after approving quality transfers")
    op.drop_column("quality_releases", "receipt_recorded_at")
    op.drop_column("quality_releases", "transfer")
