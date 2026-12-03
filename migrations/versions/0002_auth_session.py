"""Add server-side login sessions."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0002_auth_session"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "auth_session",
        sa.Column("token_hash", mysql.BINARY(32), primary_key=True),
        sa.Column("user_account_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.Column("last_activity_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.Column("revoked_at", mysql.DATETIME(fsp=3), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_account_id"], ["user_account.user_account_id"],
            name="fk_auth_session_account", ondelete="RESTRICT", onupdate="RESTRICT",
        ),
        mysql_engine="InnoDB",
    )


def downgrade() -> None:
    op.drop_table("auth_session")
