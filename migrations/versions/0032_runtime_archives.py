"""Keep the backend code of every runtime that saved a verifiable scenario."""

import sqlalchemy as sa
from alembic import op

revision = "0032_runtime_archives"
down_revision = "0031_production_event_ledger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "runtime_source_files",
        sa.Column("sha256", sa.String(64), primary_key=True),
        sa.Column("content", sa.Text(), nullable=False),
    )
    op.create_table(
        "runtime_archives",
        sa.Column("runtime", sa.String(80), primary_key=True),
        sa.Column("archive_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("python", sa.String(32), nullable=False),
        sa.Column("ortools", sa.String(32), nullable=False),
        sa.Column("system", sa.String(32), nullable=False),
        sa.Column("machine", sa.String(32), nullable=False),
        sa.Column("files", sa.JSON(), nullable=False),
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM runtime_archives LIMIT 1")).scalar():
        raise RuntimeError("Downgrade requires a backup restore after archiving scheduling runtimes")
    op.drop_table("runtime_archives")
    op.drop_table("runtime_source_files")
