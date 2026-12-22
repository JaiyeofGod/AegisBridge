"""Local network metadata, offline intelligence provenance and rule validation."""
import sqlalchemy as sa
from alembic import op

revision = "20261219_0027"
down_revision = "20261218_0026"
branch_labels = None
depends_on = None


def base_columns():
    return [
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    ]


def upgrade():
    op.create_table("local_snapshot_imports", *base_columns(),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("source_date", sa.Date(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("matched_count", sa.Integer(), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "source", "sha256", name="local_snapshot_digest"),
    )
    op.create_index("ix_local_snapshot_imports_organization_id", "local_snapshot_imports", ["organization_id"])
    op.create_table("local_network_events", *base_columns(),
        sa.Column("event_key", sa.String(64), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("sensor", sa.String(64), nullable=False),
        sa.Column("interface", sa.String(64), nullable=False),
        sa.Column("subnet", sa.String(43), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("local_address", sa.String(45), nullable=False),
        sa.Column("peer_address", sa.String(45)),
        sa.Column("protocol", sa.String(16)),
        sa.Column("rule_id", sa.String(32)),
        sa.Column("rule_level", sa.Integer()),
        sa.Column("packet_count", sa.BigInteger()),
        sa.Column("byte_count", sa.BigInteger()),
        sa.UniqueConstraint("organization_id", "event_key", name="local_network_event_key"),
    )
    op.create_index("ix_local_network_events_organization_id", "local_network_events", ["organization_id"])
    op.create_index("ix_local_network_events_observed_at", "local_network_events", ["observed_at"])
    op.create_table("local_rule_validations", *base_columns(),
        sa.Column("pack_sha256", sa.String(64), nullable=False),
        sa.Column("fixture_sha256", sa.String(64), nullable=False),
        sa.Column("passed_count", sa.Integer(), nullable=False),
        sa.Column("case_count", sa.Integer(), nullable=False),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "pack_sha256", name="local_rule_pack_digest"),
    )
    op.create_index("ix_local_rule_validations_organization_id", "local_rule_validations", ["organization_id"])

    op.create_table("local_osv_references", *base_columns(),
        sa.Column("advisory_id", sa.String(128), nullable=False),
        sa.Column("cve_id", sa.String(32), nullable=False),
        sa.Column("modified_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True)),
        sa.Column("snapshot_sha256", sa.String(64), nullable=False),
        sa.UniqueConstraint("organization_id", "advisory_id", "cve_id", name="local_osv_reference"),
    )
    op.create_index("ix_local_osv_references_organization_id", "local_osv_references", ["organization_id"])


def downgrade():
    for table in ("local_osv_references", "local_rule_validations", "local_network_events", "local_snapshot_imports"):
        op.drop_table(table)
