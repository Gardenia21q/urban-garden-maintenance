"""Track plan decisions while preserving the active flag of existing plans."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0008_plan_review"
down_revision = "0007_inventory_movements"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("maintenance_plan", sa.Column("review_status", sa.String(24), nullable=False, server_default="PENDING"))
    op.add_column("maintenance_plan", sa.Column("reviewed_by", mysql.BIGINT(unsigned=True)))
    op.add_column("maintenance_plan", sa.Column("reviewed_at", mysql.DATETIME(fsp=3)))
    op.alter_column("maintenance_plan", "is_active", existing_type=mysql.TINYINT(unsigned=True),
                    existing_nullable=False, server_default="0")
    op.execute(sa.text("UPDATE maintenance_plan SET review_status='APPROVED' WHERE is_active=1"))
    op.create_foreign_key("fk_plan_reviewer", "maintenance_plan", "user_account",
                          ["reviewed_by"], ["user_account_id"], ondelete="RESTRICT")
    op.create_check_constraint(
        "ck_plan_review_state", "maintenance_plan",
        "(review_status='PENDING' AND is_active=0 AND reviewed_by IS NULL AND reviewed_at IS NULL) OR "
        "(review_status='APPROVED' AND is_active=1 AND (reviewed_by IS NULL)=(reviewed_at IS NULL)) OR "
        "(review_status='REJECTED' AND is_active=0 AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)",
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM maintenance_plan WHERE reviewed_by IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Plan review history must be preserved before removing this migration.")
    op.drop_constraint("ck_plan_review_state", "maintenance_plan", type_="check")
    op.drop_constraint("fk_plan_reviewer", "maintenance_plan", type_="foreignkey")
    for column in ("reviewed_at", "reviewed_by", "review_status"):
        op.drop_column("maintenance_plan", column)
    op.alter_column("maintenance_plan", "is_active", existing_type=mysql.TINYINT(unsigned=True),
                    existing_nullable=False, server_default="1")
