"""Persist local alert windows and continuation atomically with alert ingestion."""
import sqlalchemy as sa
from alembic import op

revision = "20261218_0026"
down_revision = "20261218_0025"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "local_alert_checkpoints",
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("source_key", sa.String(64), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True)),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("after_ms", sa.BigInteger()),
        sa.Column("after_id", sa.String(64)),
    )


def downgrade():
    op.drop_table("local_alert_checkpoints")
