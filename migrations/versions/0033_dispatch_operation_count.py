"""Store how many operations each released plan holds, so a list does not have to read every release file."""

import sqlalchemy as sa
from alembic import op

revision = "0033_dispatch_operation_count"
down_revision = "0032_runtime_archives"
branch_labels = None
depends_on = None


def upgrade() -> None:
    releases = sa.table(
        "schedule_dispatches", sa.column("id", sa.Integer), sa.column("manifest", sa.JSON),
        sa.column("operation_count", sa.Integer),
    )
    connection = op.get_bind()
    # Counted here and not in SQL: PostgreSQL cannot read inside a file that holds \u0000. One file at a time, and
    # before the column is added, because that locks the table. A release saved meanwhile keeps NULL: count the file.
    counts = {}
    for release_id in connection.execute(sa.select(releases.c.id)).scalars().all():
        manifest = connection.execute(sa.select(releases.c.manifest).where(releases.c.id == release_id)).scalar_one()
        counts[release_id] = len(manifest["operations"])
    op.add_column("schedule_dispatches", sa.Column("operation_count", sa.Integer(), nullable=True))
    for release_id, count in counts.items():
        connection.execute(releases.update().where(releases.c.id == release_id).values(operation_count=count))


def downgrade() -> None:
    op.drop_column("schedule_dispatches", "operation_count")
