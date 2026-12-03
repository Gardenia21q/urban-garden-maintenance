"""Record inventory operations and preserve any balances already in the database."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0007_inventory_movements"
down_revision = "0006_resource_ledger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "inventory_movement",
        sa.Column("inventory_movement_id", mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column("material_id", mysql.BIGINT(unsigned=True)),
        sa.Column("pesticide_id", mysql.BIGINT(unsigned=True)),
        sa.Column("movement_type", sa.String(24), nullable=False),
        sa.Column("quantity_delta", sa.Numeric(12, 4), nullable=False),
        sa.Column("stock_after", sa.Numeric(12, 4), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("operator_id", mysql.BIGINT(unsigned=True)),
        sa.Column("occurred_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.ForeignKeyConstraint(["material_id"], ["material.material_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["pesticide_id"], ["pesticide.pesticide_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["operator_id"], ["user_account.user_account_id"], ondelete="RESTRICT"),
        sa.CheckConstraint("(material_id IS NULL) <> (pesticide_id IS NULL)", name="ck_inventory_movement_item"),
        sa.CheckConstraint(
            "(movement_type='OPENING' AND operator_id IS NULL AND quantity_delta=stock_after AND quantity_delta>0) OR "
            "(movement_type='REPLENISHMENT' AND operator_id IS NOT NULL AND quantity_delta>0) OR "
            "(movement_type='CONSUMPTION' AND operator_id IS NOT NULL AND quantity_delta<0)",
            name="ck_inventory_movement_delta",
        ),
        sa.CheckConstraint("stock_after>=0", name="ck_inventory_movement_balance"),
        sa.Index("idx_inventory_material_history", "material_id", "inventory_movement_id"),
        sa.Index("idx_inventory_pesticide_history", "pesticide_id", "inventory_movement_id"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )
    for table in ("material", "pesticide"):
        op.execute(sa.text(
            f"INSERT INTO inventory_movement({table}_id,movement_type,quantity_delta,stock_after,reason,occurred_at) "
            f"SELECT {table}_id,'OPENING',stock_quantity,stock_quantity,'期初余额',UTC_TIMESTAMP(3) "
            f"FROM {table} WHERE stock_quantity>0"
        ))


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM inventory_movement LIMIT 1")).first():
        raise RuntimeError("Inventory history must be preserved before removing this migration.")
    op.drop_table("inventory_movement")
