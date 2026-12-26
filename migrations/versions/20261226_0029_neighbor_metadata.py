"""Optional local neighbor MAC metadata and cache state."""
import sqlalchemy as sa
from alembic import op

revision = "20261226_0029"
down_revision = "20261222_0028"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("local_network_events", sa.Column("mac_address", sa.String(17), nullable=True))
    op.add_column("local_network_events", sa.Column("neighbor_state", sa.String(16), nullable=True))


def downgrade():
    op.drop_column("local_network_events", "neighbor_state")
    op.drop_column("local_network_events", "mac_address")
