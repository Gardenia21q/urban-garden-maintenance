"""Preserve ownership, duplicate matching and assignment of feedback."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0021_feedback_workflow"
down_revision = "0020_fulfillment_reminders"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("public_feedback", sa.Column("reporter_user_account_id", mysql.BIGINT(unsigned=True)))
    op.add_column("public_feedback", sa.Column("location_key", sa.BINARY(32)))
    op.add_column("public_feedback", sa.Column("responsible_unit_name", sa.String(120)))
    op.create_foreign_key("fk_feedback_reporter", "public_feedback", "user_account",
                          ["reporter_user_account_id"], ["user_account_id"], ondelete="RESTRICT")
    op.create_index("idx_feedback_duplicate", "public_feedback",
                    ["reporter_user_account_id", "feedback_type", "location_key", "submitted_at"])


def downgrade():
    if op.get_bind().execute(sa.text(
        "SELECT 1 FROM public_feedback WHERE reporter_user_account_id IS NOT NULL "
        "OR responsible_unit_name IS NOT NULL LIMIT 1"
    )).first():
        raise RuntimeError("Feedback ownership and assignments must be preserved.")
    op.drop_constraint("fk_feedback_reporter", "public_feedback", type_="foreignkey")
    op.drop_index("idx_feedback_duplicate", table_name="public_feedback")
    for column in ("responsible_unit_name", "location_key", "reporter_user_account_id"):
        op.drop_column("public_feedback", column)
