"""Persist provenance for newly created schedule versions."""
from alembic import op
import sqlalchemy as sa

revision = '0007_schedule_provenance'
down_revision = '0006_solve_requests'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('schedule_versions', sa.Column('provenance', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('schedule_versions', 'provenance')
