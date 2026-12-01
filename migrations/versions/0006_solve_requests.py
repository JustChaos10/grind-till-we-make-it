"""Persist atomic optimization retry receipts."""

from alembic import op
import sqlalchemy as sa

revision = "0006_solve_requests"
down_revision = "0005_import_batches"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "solve_requests",
        sa.Column("key_hash", sa.String(64), primary_key=True),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("response", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("solve_requests")
