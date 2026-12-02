"""Attribute factory import batches to named administrators."""

import sqlalchemy as sa
from alembic import op

revision = "0019_import_actor"
down_revision = "0018_stage_transfers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("import_batches", sa.Column("actor_id", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("import_batches", "actor_id")
