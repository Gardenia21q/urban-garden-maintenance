"""Permit at most one active rework for a failed parent order."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0012_open_rework"
down_revision = "0011_inspection_submission"
branch_labels = None
depends_on = None

OPEN_ORDER = (
    "order_status IN ('PENDING_DISPATCH','DISPATCHED','IN_PROGRESS') "
    "OR (order_status='COMPLETED' AND acceptance_result IS NULL)"
)


def upgrade() -> None:
    duplicate = op.get_bind().execute(sa.text(
        f"SELECT parent_work_order_id FROM work_order WHERE parent_work_order_id IS NOT NULL AND ({OPEN_ORDER}) "
        "GROUP BY parent_work_order_id HAVING COUNT(*)>1 LIMIT 1"
    )).scalar_one_or_none()
    if duplicate is not None:
        raise RuntimeError(f"Resolve duplicated active rework records for order {duplicate} before migration.")
    op.add_column("work_order", sa.Column(
        "active_rework_parent_id", mysql.BIGINT(unsigned=True),
        sa.Computed(f"CASE WHEN {OPEN_ORDER} THEN parent_work_order_id ELSE NULL END"),
    ))
    op.create_index("uq_open_rework_per_parent", "work_order", ["active_rework_parent_id"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_open_rework_per_parent", table_name="work_order")
    op.drop_column("work_order", "active_rework_parent_id")
