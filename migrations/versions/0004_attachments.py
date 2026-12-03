"""Store private upload metadata and its eventual business record."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0004_attachments"
down_revision = "0003_account_team"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "attachment",
        sa.Column("attachment_id", sa.CHAR(32), primary_key=True),
        sa.Column("uploader_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("context_kind", sa.String(24), nullable=False),
        sa.Column("media_type", sa.String(24), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=3), nullable=False),
        sa.Column("work_order_id", mysql.BIGINT(unsigned=True)),
        sa.Column("work_log_id", mysql.BIGINT(unsigned=True)),
        sa.Column("pest_monitoring_id", mysql.BIGINT(unsigned=True)),
        sa.Column("public_feedback_id", mysql.BIGINT(unsigned=True)),
        sa.ForeignKeyConstraint(["uploader_id"], ["user_account.user_account_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["work_order_id"], ["work_order.work_order_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["work_log_id"], ["work_log.work_log_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["pest_monitoring_id"], ["pest_monitoring.pest_monitoring_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["public_feedback_id"], ["public_feedback.public_feedback_id"], ondelete="RESTRICT"),
        sa.CheckConstraint(
            "(context_kind='work_log' AND work_order_id IS NOT NULL "
            "AND pest_monitoring_id IS NULL AND public_feedback_id IS NULL) OR "
            "(context_kind='pest_monitoring' AND work_order_id IS NULL "
            "AND work_log_id IS NULL AND public_feedback_id IS NULL) OR "
            "(context_kind='public_feedback' AND work_order_id IS NULL "
            "AND work_log_id IS NULL AND pest_monitoring_id IS NULL)",
            name="ck_attachment_context",
        ),
        sa.CheckConstraint("media_type IN ('image/jpeg','image/png')", name="ck_attachment_media_type"),
        sa.Index("idx_attachment_created", "created_at"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM attachment LIMIT 1")).first():
        raise RuntimeError("Attachment metadata must be backed up before removing this migration.")
    op.drop_table("attachment")
