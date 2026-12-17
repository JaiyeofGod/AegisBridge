"""Track when endpoint status was actually observed."""

import sqlalchemy as sa
from alembic import op

revision = "20261216_0023"
down_revision = "20261215_0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("assets", sa.Column("telemetry_observed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("assets", "telemetry_observed_at")
