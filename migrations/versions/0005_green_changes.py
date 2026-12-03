"""Preserve proposed green-space changes and protect against stale approvals."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0005_green_changes"
down_revision = "0004_attachments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("green_space", sa.Column("record_version", mysql.BIGINT(unsigned=True),
                                         nullable=False, server_default="1"))
    op.create_table(
        "green_space_change",
        sa.Column("green_space_change_id", mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column("green_space_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("base_version", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("previous_values", mysql.JSON(), nullable=False),
        sa.Column("proposed_values", mysql.JSON(), nullable=False),
        sa.Column("requested_by", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("requested_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.Column("review_status", sa.String(24), nullable=False, server_default="PENDING"),
        sa.Column("reviewed_by", mysql.BIGINT(unsigned=True)),
        sa.Column("reviewed_at", mysql.DATETIME(fsp=3)),
        sa.ForeignKeyConstraint(["green_space_id"], ["green_space.green_space_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["requested_by"], ["user_account.user_account_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["reviewed_by"], ["user_account.user_account_id"], ondelete="RESTRICT"),
        sa.CheckConstraint(
            "(review_status='PENDING' AND reviewed_by IS NULL AND reviewed_at IS NULL) OR "
            "(review_status IN ('APPROVED','REJECTED') AND reviewed_by IS NOT NULL "
            "AND reviewed_at IS NOT NULL AND reviewed_at>=requested_at)",
            name="ck_green_change_review",
        ),
        sa.Index("idx_green_change_history", "green_space_id", "green_space_change_id"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM green_space_change LIMIT 1")).first():
        raise RuntimeError("Green-space change history must be preserved before removing this migration.")
    op.drop_table("green_space_change")
    op.drop_column("green_space", "record_version")
