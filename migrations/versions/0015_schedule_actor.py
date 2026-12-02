"""Attribute schedule lifecycle events to the authenticated administrator."""

from alembic import op
import sqlalchemy as sa

revision = "0015_schedule_actor"
down_revision = "0014_schedule_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("schedule_lifecycle_events", sa.Column("actor_id", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("schedule_lifecycle_events", "actor_id")
