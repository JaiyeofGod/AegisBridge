"""Explicit locally approved cross-domain relationships and review requests."""
from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDMixin, human_id_column


class LocalCaseContext(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "local_case_contexts"
    __table_args__ = (UniqueConstraint("incident_id", name="local_case_incident"),)
    incident_id: Mapped[UUID] = mapped_column(ForeignKey("incidents.id"), index=True)
    alert_id: Mapped[UUID | None] = mapped_column(ForeignKey("alert_references.id"))
    risk_id: Mapped[UUID | None] = mapped_column(ForeignKey("risks.id"))
    vulnerability_id: Mapped[UUID | None] = mapped_column(ForeignKey("vulnerabilities.id"))
    playbook: Mapped[str] = mapped_column(String(32))


class LocalControlTrace(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "local_control_traces"
    __table_args__ = (UniqueConstraint("test_id", "evidence_id", name="local_test_evidence"),)
    test_id: Mapped[UUID] = mapped_column(ForeignKey("control_tests.id"), index=True)
    evidence_id: Mapped[UUID] = mapped_column(ForeignKey("evidence.id"))
    sha256: Mapped[str] = mapped_column(String(64))


class LocalAccessRequest(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "local_access_requests"
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    human_id: Mapped[str] = human_id_column()
    requester_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    reviewer_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    role_name: Mapped[str] = mapped_column(String(80))
    rationale: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32))
    decision_note: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LocalControlTarget(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "local_control_targets"
    __table_args__ = (UniqueConstraint("control_id", name="local_control_target"),)
    control_id: Mapped[UUID] = mapped_column(ForeignKey("controls.id"), index=True)
    target_status: Mapped[str] = mapped_column(String(32))
    rationale: Mapped[str] = mapped_column(Text)
