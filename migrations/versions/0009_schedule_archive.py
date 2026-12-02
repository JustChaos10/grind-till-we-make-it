"""Record when an administrator archived a saved schedule."""

import sqlalchemy as sa
from alembic import op

revision = "0009_schedule_archive"
down_revision = "0008_published_schedules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("schedule_versions", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("schedule_versions", "archived_at")
