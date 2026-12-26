"""Local-only metadata; never store packet content, credentials or raw feeds."""
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDMixin


class LocalSnapshotImport(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "local_snapshot_imports"
    __table_args__ = (UniqueConstraint("organization_id", "source", "sha256", name="local_snapshot_digest"),)

    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    source: Mapped[str] = mapped_column(String(16))
    source_date: Mapped[date] = mapped_column(Date)
    sha256: Mapped[str] = mapped_column(String(64))
    row_count: Mapped[int] = mapped_column(Integer)
    matched_count: Mapped[int] = mapped_column(Integer)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LocalNetworkEvent(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "local_network_events"
    __table_args__ = (UniqueConstraint("organization_id", "event_key", name="local_network_event_key"),)

    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    event_key: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(16))
    sensor: Mapped[str] = mapped_column(String(64))
    interface: Mapped[str] = mapped_column(String(64))
    subnet: Mapped[str] = mapped_column(String(43))
    kind: Mapped[str] = mapped_column(String(16))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    local_address: Mapped[str] = mapped_column(String(45))
    peer_address: Mapped[str | None] = mapped_column(String(45))
    mac_address: Mapped[str | None] = mapped_column(String(17))
    neighbor_state: Mapped[str | None] = mapped_column(String(16))
    protocol: Mapped[str | None] = mapped_column(String(16))
    rule_id: Mapped[str | None] = mapped_column(String(32))
    rule_level: Mapped[int | None] = mapped_column(Integer)
    packet_count: Mapped[int | None] = mapped_column(BigInteger)
    byte_count: Mapped[int | None] = mapped_column(BigInteger)


class LocalRuleValidation(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "local_rule_validations"
    __table_args__ = (UniqueConstraint("organization_id", "pack_sha256", name="local_rule_pack_digest"),)

    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    pack_sha256: Mapped[str] = mapped_column(String(64))
    fixture_sha256: Mapped[str] = mapped_column(String(64))
    passed_count: Mapped[int] = mapped_column(Integer)
    case_count: Mapped[int] = mapped_column(Integer)
    validated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LocalOsvReference(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "local_osv_references"
    __table_args__ = (UniqueConstraint("organization_id", "advisory_id", "cve_id", name="local_osv_reference"),)

    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    advisory_id: Mapped[str] = mapped_column(String(128))
    cve_id: Mapped[str] = mapped_column(String(32))
    modified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    snapshot_sha256: Mapped[str] = mapped_column(String(64))
