"""Local case links, test evidence provenance and access requests."""
import sqlalchemy as sa
from alembic import op

revision = "20261222_0028"
down_revision = "20261219_0027"
branch_labels = None
depends_on = None


def base():
    return [
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    ]


def upgrade():
    op.create_table("local_case_contexts", *base(),
        sa.Column("incident_id", sa.Uuid(), sa.ForeignKey("incidents.id"), nullable=False),
        sa.Column("alert_id", sa.Uuid(), sa.ForeignKey("alert_references.id")),
        sa.Column("risk_id", sa.Uuid(), sa.ForeignKey("risks.id")),
        sa.Column("vulnerability_id", sa.Uuid(), sa.ForeignKey("vulnerabilities.id")),
        sa.Column("playbook", sa.String(32), nullable=False),
        sa.UniqueConstraint("incident_id", name="local_case_incident"))
    op.create_index("ix_local_case_contexts_incident_id", "local_case_contexts", ["incident_id"])
    op.create_table("local_control_traces", *base(),
        sa.Column("test_id", sa.Uuid(), sa.ForeignKey("control_tests.id"), nullable=False),
        sa.Column("evidence_id", sa.Uuid(), sa.ForeignKey("evidence.id"), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.UniqueConstraint("test_id", "evidence_id", name="local_test_evidence"))
    op.create_index("ix_local_control_traces_test_id", "local_control_traces", ["test_id"])
    op.create_table("local_access_requests", *base(),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("human_id", sa.String(32), unique=True, nullable=False),
        sa.Column("requester_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("reviewer_id", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("role_name", sa.String(80), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("decision_note", sa.Text()),
        sa.Column("decided_at", sa.DateTime(timezone=True)))
    op.create_index("ix_local_access_requests_organization_id", "local_access_requests", ["organization_id"])
    op.create_table("local_control_targets", *base(),
        sa.Column("control_id", sa.Uuid(), sa.ForeignKey("controls.id"), nullable=False),
        sa.Column("target_status", sa.String(32), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.UniqueConstraint("control_id", name="local_control_target"))
    op.create_index("ix_local_control_targets_control_id", "local_control_targets", ["control_id"])


def downgrade():
    for table in ("local_control_targets", "local_access_requests", "local_control_traces", "local_case_contexts"):
        op.drop_table(table)
