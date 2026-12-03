"""Link material consumption movements to their retained work-log lines."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0010_material_movement"
down_revision = "0009_order_assignment"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("inventory_movement", sa.Column("material_usage_id", mysql.BIGINT(unsigned=True)))
    op.create_unique_constraint("uq_inventory_material_usage", "inventory_movement", ["material_usage_id"])
    op.create_foreign_key("fk_movement_material_usage", "inventory_movement", "material_usage",
                          ["material_usage_id"], ["material_usage_id"], ondelete="RESTRICT")
    op.create_check_constraint("ck_movement_usage_kind", "inventory_movement",
                               "material_usage_id IS NULL OR (material_id IS NOT NULL AND movement_type='CONSUMPTION')")


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM inventory_movement WHERE material_usage_id IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Material usage links must be preserved before removing this migration.")
    op.drop_constraint("ck_movement_usage_kind", "inventory_movement", type_="check")
    op.drop_constraint("fk_movement_material_usage", "inventory_movement", type_="foreignkey")
    op.drop_constraint("uq_inventory_material_usage", "inventory_movement", type_="unique")
    op.drop_column("inventory_movement", "material_usage_id")
