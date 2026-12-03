"""Original 34-table schema, verified and stamped by the initializer."""

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    raise RuntimeError("Run python -m garden_app.baseline to initialize or adopt the baseline.")


def downgrade() -> None:
    raise RuntimeError("The installation baseline is not destructive; use a verified backup.")
