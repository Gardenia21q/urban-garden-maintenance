"""Store when and by whom the assigned crew accepted an order."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0009_order_assignment"
down_revision = "0008_plan_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("work_order", sa.Column("assignment_accepted_by", mysql.BIGINT(unsigned=True)))
    op.add_column("work_order", sa.Column("assignment_accepted_at", mysql.DATETIME(fsp=3)))
    op.create_foreign_key("fk_order_assignment_actor", "work_order", "user_account",
                          ["assignment_accepted_by"], ["user_account_id"], ondelete="RESTRICT")
    op.create_check_constraint(
        "ck_order_assignment_fields", "work_order",
        "(assignment_accepted_at IS NULL AND assignment_accepted_by IS NULL) OR "
        "(assignment_accepted_at IS NOT NULL AND assignment_accepted_by IS NOT NULL "
        "AND dispatched_at IS NOT NULL AND assignment_accepted_at>=dispatched_at)",
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM work_order WHERE assignment_accepted_at IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Work order assignment history must be preserved before removing this migration.")
    op.drop_constraint("ck_order_assignment_fields", "work_order", type_="check")
    op.drop_constraint("fk_order_assignment_actor", "work_order", type_="foreignkey")
    op.drop_column("work_order", "assignment_accepted_at")
    op.drop_column("work_order", "assignment_accepted_by")
