"""Keep one reminder per agreement and period."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0020_fulfillment_reminders"
down_revision = "0019_adoption_review_at"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fulfillment_reminder",
        sa.Column("adoption_agreement_id", mysql.BIGINT(unsigned=True), primary_key=True),
        sa.Column("cycle_number", mysql.INTEGER(unsigned=True), primary_key=True),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("generated_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.ForeignKeyConstraint(["adoption_agreement_id"], ["adoption_agreement.adoption_agreement_id"], ondelete="RESTRICT"),
        sa.CheckConstraint("cycle_number>0", name="ck_fulfillment_reminder_cycle"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM fulfillment_reminder LIMIT 1")).first():
        raise RuntimeError("Fulfillment reminders must be preserved before removing this migration.")
    op.drop_table("fulfillment_reminder")
