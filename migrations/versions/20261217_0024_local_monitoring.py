"""Persist local vulnerability continuation and bounded endpoint health history."""

import sqlalchemy as sa
from alembic import op

revision = "20261217_0024"
down_revision = "20261216_0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "local_finding_checkpoints",
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("source_key", sa.String(64), nullable=False),
        sa.Column("after_host", sa.String(120)),
        sa.Column("after_cve", sa.String(32)),
    )
    op.create_table(
        "asset_health_observations",
        sa.Column("asset_id", sa.Uuid(), sa.ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("status", sa.String(64), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("asset_health_observations")
    op.drop_table("local_finding_checkpoints")
