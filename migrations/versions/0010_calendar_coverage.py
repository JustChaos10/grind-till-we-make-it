"""Record the planning clock for recurring resource calendars."""

import sqlalchemy as sa
from alembic import op

revision = "0010_calendar_coverage"
down_revision = "0009_schedule_archive"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("resources", sa.Column("calendar_coverage", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("resources", "calendar_coverage")
