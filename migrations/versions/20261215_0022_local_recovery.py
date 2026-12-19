"""Store only a verifier for the optional local recovery key."""

import sqlalchemy as sa
from alembic import op

revision = "20261215_0022"
down_revision = "20261029_0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_credentials", sa.Column("recovery_digest", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("user_credentials", "recovery_digest")
