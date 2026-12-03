"""Record when a completed work order entered the inspection queue."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0011_inspection_submission"
down_revision = "0010_material_movement"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("work_order", sa.Column("inspection_submitted_at", mysql.DATETIME(fsp=3)))
    op.add_column("work_order", sa.Column("inspection_submitted_by", mysql.BIGINT(unsigned=True)))
    op.create_foreign_key("fk_order_submission_actor", "work_order", "user_account",
                          ["inspection_submitted_by"], ["user_account_id"], ondelete="RESTRICT")
    op.create_check_constraint(
        "ck_order_submission_fields", "work_order",
        "(inspection_submitted_at IS NULL AND inspection_submitted_by IS NULL) OR "
        "(inspection_submitted_at IS NOT NULL AND inspection_submitted_by IS NOT NULL "
        "AND completed_at IS NOT NULL AND inspection_submitted_at>=completed_at)",
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM work_order WHERE inspection_submitted_at IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Inspection submission history must be preserved before removing this migration.")
    op.drop_constraint("ck_order_submission_fields", "work_order", type_="check")
    op.drop_constraint("fk_order_submission_actor", "work_order", type_="foreignkey")
    op.drop_column("work_order", "inspection_submitted_by")
    op.drop_column("work_order", "inspection_submitted_at")
