"""Bind new adoption applications to the signed-in applicant."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0018_adoption_owner"
down_revision = "0017_irrigation_advice"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("adoption_application", sa.Column("applicant_user_account_id", mysql.BIGINT(unsigned=True)))
    op.create_index("idx_adoption_application_owner", "adoption_application",
                    ["applicant_user_account_id", "adoption_application_id"])
    op.create_foreign_key("fk_adoption_application_owner", "adoption_application", "user_account",
                          ["applicant_user_account_id"], ["user_account_id"], ondelete="RESTRICT")


def downgrade() -> None:
    if op.get_bind().execute(sa.text(
        "SELECT 1 FROM adoption_application WHERE applicant_user_account_id IS NOT NULL LIMIT 1"
    )).first():
        raise RuntimeError("Application ownership must be preserved before removing this migration.")
    op.drop_constraint("fk_adoption_application_owner", "adoption_application", type_="foreignkey")
    op.drop_index("idx_adoption_application_owner", table_name="adoption_application")
    op.drop_column("adoption_application", "applicant_user_account_id")
