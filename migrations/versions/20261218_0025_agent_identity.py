"""Bind observed Wazuh agent IDs to existing local asset identities."""

import sqlalchemy as sa
from alembic import op

revision = "20261218_0025"
down_revision = "20261217_0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing telemetry assets are intentionally unbound until the first
    # successful inventory poll. No identity is inferred from historical data.
    op.add_column("assets", sa.Column("wazuh_agent_id", sa.String(16), nullable=True))
    op.create_unique_constraint(
        "asset_wazuh_agent", "assets", ["organization_id", "wazuh_agent_id"]
    )


def downgrade() -> None:
    op.drop_constraint("asset_wazuh_agent", "assets", type_="unique")
    op.drop_column("assets", "wazuh_agent_id")
