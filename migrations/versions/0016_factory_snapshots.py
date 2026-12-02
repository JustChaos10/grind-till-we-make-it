"""Retain original factory inputs for historical scenario replay."""

from alembic import op
import sqlalchemy as sa

revision = "0016_factory_snapshots"
down_revision = "0015_schedule_actor"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "factory_snapshots",
        sa.Column("id", sa.String(71), primary_key=True),
        sa.Column("schema_version", sa.Integer, nullable=False),
        sa.Column("payload", sa.JSON, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("factory_snapshots")
