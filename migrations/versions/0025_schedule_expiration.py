"""Keep lifecycle records after an archived schedule expires."""

import sqlalchemy as sa
from alembic import op

revision = "0025_schedule_expiration"
down_revision = "0024_work_order_lot_splits"
branch_labels = None
depends_on = None

TABLE = "schedule_lifecycle_events"
FK = "schedule_lifecycle_events_schedule_version_id_fkey"
CHECK = "ck_schedule_lifecycle_events_action_source"
OLD_ACTIONS = (
    "(source = 'manual' AND action IN ('archive', 'restore') AND retention_cutoff IS NULL)"
    " OR (source = 'retention' AND action = 'archive' AND retention_cutoff IS NOT NULL)"
)
NEW_ACTIONS = OLD_ACTIONS + (
    " OR (source = 'expiration' AND action = 'expire' AND retention_cutoff IS NOT NULL AND actor_id IS NOT NULL)"
)
NAMES = {"fk": "%(table_name)s_%(column_0_name)s_fkey"}


def upgrade() -> None:
    with op.batch_alter_table(TABLE, naming_convention=NAMES) as batch:
        batch.drop_constraint(FK, type_="foreignkey")
        batch.drop_constraint(CHECK, type_="check")
        batch.create_check_constraint(CHECK, NEW_ACTIONS)


def downgrade() -> None:
    if op.get_bind().execute(sa.text(
        "SELECT 1 FROM schedule_lifecycle_events WHERE action = 'expire' LIMIT 1"
    )).scalar():
        raise RuntimeError("Downgrade requires a backup restore after a schedule expires")
    with op.batch_alter_table(TABLE, naming_convention=NAMES) as batch:
        batch.drop_constraint(CHECK, type_="check")
        batch.create_check_constraint(CHECK, OLD_ACTIONS)
        batch.create_foreign_key(FK, "schedule_versions", ["schedule_version_id"], ["id"], ondelete="RESTRICT")
