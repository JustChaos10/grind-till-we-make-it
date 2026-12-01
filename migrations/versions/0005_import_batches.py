"""Persist import audit batches.

Revision ID: 0005_import_batches
Revises: 0004_work_order_plant
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_import_batches"
down_revision = "0004_work_order_plant"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("import_batches",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_timestamp", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created", sa.Integer(), nullable=False),
        sa.Column("updated", sa.Integer(), nullable=False),
        sa.Column("unchanged", sa.Integer(), nullable=False),
        sa.Column("rejected", sa.Integer(), nullable=False),
        sa.Column("rejected_rows", sa.JSON(), nullable=False))
    op.create_index("ix_import_batches_source", "import_batches", ["source"])


def downgrade():
    op.drop_index("ix_import_batches_source", table_name="import_batches")
    op.drop_table("import_batches")
