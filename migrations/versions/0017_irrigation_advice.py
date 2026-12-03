"""Record how each synthetic or manually supplied suggestion was generated."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0017_irrigation_advice"
down_revision = "0016_pest_effect_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("irrigation_suggestion", sa.Column("should_irrigate", mysql.TINYINT(unsigned=True)))
    op.add_column("irrigation_suggestion", sa.Column("evaluation_data", mysql.JSON()))
    op.create_check_constraint(
        "ck_irrigation_evaluation_fields", "irrigation_suggestion",
        "(should_irrigate IS NULL AND evaluation_data IS NULL) OR "
        "(should_irrigate IS NOT NULL AND should_irrigate IN (0,1) AND evaluation_data IS NOT NULL)",
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM irrigation_suggestion WHERE evaluation_data IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Irrigation evaluation data must be preserved before removing this migration.")
    op.drop_constraint("ck_irrigation_evaluation_fields", "irrigation_suggestion", type_="check")
    op.drop_column("irrigation_suggestion", "evaluation_data")
    op.drop_column("irrigation_suggestion", "should_irrigate")
