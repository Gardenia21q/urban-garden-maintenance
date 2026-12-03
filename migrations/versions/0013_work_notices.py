"""Store one reminder of each type per work order."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0013_work_notices"
down_revision = "0012_open_rework"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "work_order_notice",
        sa.Column("work_order_id", mysql.BIGINT(unsigned=True), primary_key=True),
        sa.Column("notice_type", sa.String(24), primary_key=True),
        sa.Column("threshold_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.Column("generated_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.ForeignKeyConstraint(["work_order_id"], ["work_order.work_order_id"], ondelete="RESTRICT"),
        sa.CheckConstraint("notice_type IN ('OVERDUE_ESCALATION','ASSIGNMENT_REMINDER')", name="ck_work_notice_type"),
        sa.CheckConstraint("generated_at>=threshold_at", name="ck_work_notice_time"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM work_order_notice LIMIT 1")).first():
        raise RuntimeError("Work order notices must be preserved before removing this migration.")
    op.drop_table("work_order_notice")
