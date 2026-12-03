"""Store the approved continuous debinding recipe on each part."""

import sqlalchemy as sa
from alembic import op

revision = "0027_debinding_recipe"
down_revision = "0026_work_order_transfers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("parts", sa.Column("debinding_recipe_id", sa.String(64), nullable=True))


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM parts WHERE debinding_recipe_id IS NOT NULL LIMIT 1")).scalar():
        raise RuntimeError("Downgrade requires a backup restore after assigning debinding recipes")
    op.drop_column("parts", "debinding_recipe_id")
