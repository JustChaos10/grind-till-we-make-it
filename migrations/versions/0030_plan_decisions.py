"""Record planners' decisions about proposed plans."""

import sqlalchemy as sa
from alembic import op

revision = "0030_plan_decisions"
down_revision = "0029_master_changes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plan_decisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("schedule_version_id", sa.String(80),
                  sa.ForeignKey("schedule_versions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("decision IN ('accepted', 'rejected', 'needs_changes')", name="ck_plan_decision_kind"),
    )
    op.create_index("ix_plan_decision_schedule", "plan_decisions", ["schedule_version_id", "id"])


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM plan_decisions LIMIT 1")).scalar():
        raise RuntimeError("Downgrade requires a backup restore after recording plan decisions")
    op.drop_table("plan_decisions")
