"""Allow a consumption movement to be reversed once."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0022_inventory_reversals"
down_revision = "0021_feedback_workflow"
branch_labels = None
depends_on = None

ORIGINAL_RULE = (
    "(movement_type='OPENING' AND operator_id IS NULL AND quantity_delta=stock_after AND quantity_delta>0) OR "
    "(movement_type='REPLENISHMENT' AND operator_id IS NOT NULL AND quantity_delta>0) OR "
    "(movement_type='CONSUMPTION' AND operator_id IS NOT NULL AND quantity_delta<0)"
)


def upgrade():
    op.add_column("inventory_movement", sa.Column("reverses_movement_id", mysql.BIGINT(unsigned=True)))
    op.create_unique_constraint("uq_inventory_reverses", "inventory_movement", ["reverses_movement_id"])
    op.create_foreign_key("fk_inventory_original_movement", "inventory_movement", "inventory_movement",
                          ["reverses_movement_id"], ["inventory_movement_id"], ondelete="RESTRICT")
    op.drop_constraint("ck_inventory_movement_delta", "inventory_movement", type_="check")
    op.create_check_constraint(
        "ck_inventory_movement_delta", "inventory_movement",
        f"(reverses_movement_id IS NULL AND ({ORIGINAL_RULE})) OR "
        "(reverses_movement_id IS NOT NULL AND movement_type='REVERSAL' AND operator_id IS NOT NULL AND quantity_delta>0)",
    )


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM inventory_movement WHERE reverses_movement_id IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Inventory reversals must be preserved.")
    op.drop_constraint("ck_inventory_movement_delta", "inventory_movement", type_="check")
    op.create_check_constraint("ck_inventory_movement_delta", "inventory_movement", ORIGINAL_RULE)
    op.drop_constraint("fk_inventory_original_movement", "inventory_movement", type_="foreignkey")
    op.drop_constraint("uq_inventory_reverses", "inventory_movement", type_="unique")
    op.drop_column("inventory_movement", "reverses_movement_id")
