"""Preserve reviewer identity and whether an effect review was late."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0016_pest_effect_review"
down_revision = "0015_pest_treatment_stock"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("pest_treatment", sa.Column("effect_reviewed_by", mysql.BIGINT(unsigned=True)))
    op.add_column("pest_treatment", sa.Column("effect_review_late", mysql.TINYINT(unsigned=True)))
    op.create_foreign_key("fk_treatment_effect_reviewer", "pest_treatment", "user_account",
                          ["effect_reviewed_by"], ["user_account_id"], ondelete="RESTRICT")
    op.create_check_constraint(
        "ck_treatment_effect_review_actor", "pest_treatment",
        "(effect_review_late IS NULL OR effect_review_late IN (0,1)) AND "
        "(effect_reviewed_by IS NULL OR (effect_reviewed_at IS NOT NULL AND effect_result IS NOT NULL "
        "AND effect_review_late IS NOT NULL AND effect_reviewed_at>=performed_at))",
    )
    op.execute(sa.text(
        "UPDATE pest_treatment SET effect_review_late=(DATEDIFF(DATE_ADD(effect_reviewed_at,INTERVAL 8 HOUR),"
        "DATE_ADD(performed_at,INTERVAL 8 HOUR))>15) WHERE effect_reviewed_at IS NOT NULL AND effect_result IS NOT NULL"
    ))


def downgrade() -> None:
    if op.get_bind().execute(sa.text(
        "SELECT 1 FROM pest_treatment WHERE effect_reviewed_by IS NOT NULL LIMIT 1"
    )).first():
        raise RuntimeError("Effect review history must be preserved before removing this migration.")
    op.drop_constraint("ck_treatment_effect_review_actor", "pest_treatment", type_="check")
    op.drop_constraint("fk_treatment_effect_reviewer", "pest_treatment", type_="foreignkey")
    op.drop_column("pest_treatment", "effect_review_late")
    op.drop_column("pest_treatment", "effect_reviewed_by")
