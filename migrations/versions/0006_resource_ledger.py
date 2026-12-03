"""Save an immutable annual resource ledger per configured district."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0006_resource_ledger"
down_revision = "0005_green_changes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "resource_ledger_snapshot",
        sa.Column("resource_ledger_snapshot_id", mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column("report_year", mysql.SMALLINT(unsigned=True), nullable=False),
        sa.Column("district_name", sa.String(64), nullable=False),
        sa.Column("published_by", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("published_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.Column("report_data", mysql.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["published_by"], ["user_account.user_account_id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("report_year", "district_name", name="uq_resource_ledger_district_year"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_bin",
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM resource_ledger_snapshot LIMIT 1")).first():
        raise RuntimeError("Published ledgers must be preserved before removing this migration.")
    op.drop_table("resource_ledger_snapshot")
