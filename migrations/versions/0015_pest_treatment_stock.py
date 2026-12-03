"""Store treatment plans, repeat-use warnings, and their consumption links."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0015_pest_treatment_stock"
down_revision = "0014_pest_alert_evaluation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("pest_treatment", sa.Column("treatment_plan", sa.Text()))
    op.add_column("pest_treatment", sa.Column("repeat_warning", mysql.JSON()))
    op.add_column("inventory_movement", sa.Column("pest_treatment_id", mysql.BIGINT(unsigned=True)))
    op.create_unique_constraint("uq_inventory_pest_treatment", "inventory_movement", ["pest_treatment_id"])
    op.create_foreign_key("fk_movement_pest_treatment", "inventory_movement", "pest_treatment",
                          ["pest_treatment_id"], ["pest_treatment_id"], ondelete="RESTRICT")
    op.create_check_constraint(
        "ck_movement_treatment_kind", "inventory_movement",
        "pest_treatment_id IS NULL OR (pesticide_id IS NOT NULL AND movement_type='CONSUMPTION')",
    )
    op.create_index("idx_treatment_repeat_use", "pest_treatment", ["pesticide_id", "performed_at"])


def downgrade() -> None:
    if op.get_bind().execute(sa.text(
        "SELECT 1 FROM pest_treatment WHERE treatment_plan IS NOT NULL OR repeat_warning IS NOT NULL LIMIT 1"
    )).first():
        raise RuntimeError("Treatment details must be preserved before removing this migration.")
    op.drop_index("idx_treatment_repeat_use", table_name="pest_treatment")
    op.drop_constraint("ck_movement_treatment_kind", "inventory_movement", type_="check")
    op.drop_constraint("fk_movement_pest_treatment", "inventory_movement", type_="foreignkey")
    op.drop_constraint("uq_inventory_pest_treatment", "inventory_movement", type_="unique")
    op.drop_column("inventory_movement", "pest_treatment_id")
    op.drop_column("pest_treatment", "repeat_warning")
    op.drop_column("pest_treatment", "treatment_plan")
