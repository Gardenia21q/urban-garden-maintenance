"""Keep the decision time for new adoption reviews."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0019_adoption_review_at"
down_revision = "0018_adoption_owner"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("adoption_application", sa.Column("reviewed_at", mysql.DATETIME(fsp=3)))
    op.create_check_constraint(
        "ck_adoption_review_time", "adoption_application",
        "reviewed_at IS NULL OR (review_status IN ('APPROVED','REJECTED') "
        "AND reviewer_user_account_id IS NOT NULL AND reviewed_at>=applied_at)",
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text(
        "SELECT 1 FROM adoption_application WHERE reviewed_at IS NOT NULL LIMIT 1"
    )).first():
        raise RuntimeError("Application review times must be preserved before removing this migration.")
    op.drop_constraint("ck_adoption_review_time", "adoption_application", type_="check")
    op.drop_column("adoption_application", "reviewed_at")
