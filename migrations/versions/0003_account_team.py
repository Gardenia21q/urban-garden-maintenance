"""Bind crew accounts to their team."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0003_account_team"
down_revision = "0002_auth_session"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_account", sa.Column("maintenance_team_id", mysql.BIGINT(unsigned=True), nullable=True))
    op.create_foreign_key(
        "fk_user_account_team", "user_account", "maintenance_team",
        ["maintenance_team_id"], ["maintenance_team_id"], ondelete="RESTRICT", onupdate="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint("fk_user_account_team", "user_account", type_="foreignkey")
    op.drop_column("user_account", "maintenance_team_id")
