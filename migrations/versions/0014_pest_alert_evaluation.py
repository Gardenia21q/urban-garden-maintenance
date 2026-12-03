"""Keep the result and matching rule snapshot of each alert evaluation."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0014_pest_alert_evaluation"
down_revision = "0013_work_notices"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pest_alert_evaluation",
        sa.Column("pest_monitoring_id", mysql.BIGINT(unsigned=True), primary_key=True),
        sa.Column("evaluated_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.Column("matching_rules", mysql.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["pest_monitoring_id"], ["pest_monitoring.pest_monitoring_id"], ondelete="RESTRICT"),
        sa.CheckConstraint("JSON_TYPE(matching_rules)='ARRAY'", name="ck_alert_matching_rules"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM pest_alert_evaluation LIMIT 1")).first():
        raise RuntimeError("Pest alert evaluations must be preserved before removing this migration.")
    op.drop_table("pest_alert_evaluation")
