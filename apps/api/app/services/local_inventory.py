"""Single local workspace. Serialize imports and agent observations per database."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.assets import Asset, AssetType
from app.models.vulnerability import AssetVulnerability, CveRecord, Vulnerability
from app.services.agent_inventory import AgentInventoryError, identity


def device(db: Session, org: UUID, host: str, observed: datetime | None = None) -> Asset:
    db.execute(text("SELECT pg_advisory_xact_lock(18882143)"))
    asset = db.scalar(select(Asset).where(Asset.organization_id == org, Asset.hostname == host))
    if asset is None:
        kind = db.scalar(select(AssetType).where(AssetType.code == "endpoint"))
        if not kind:
            kind = AssetType(code="endpoint", name="Endpoint")
            db.add(kind)
            db.flush()
        asset = Asset(
            organization_id=org,
            asset_type_id=kind.id,
            hostname=host,
            name=host,
            human_id=f"AST-{uuid4().hex[:12].upper()}",
            criticality="unknown",
            exposure="unknown",
            lifecycle="active",
            environment_name="local",
            data_classification="unknown",
            telemetry_status="not_connected",
        )
        db.add(asset)
        db.flush()
    if observed and (not asset.last_seen_at or observed > asset.last_seen_at):
        asset.last_seen_at = observed
        if asset.telemetry_status == "not_connected":
            asset.telemetry_status = "alert_observed"
    return asset


def bind_agent(db: Session, org: UUID, host: str, agent_id: str) -> Asset:
    """Bind an agent in the single local manager scope; never reassign silently.

    The same transaction lock used by alert/findings inventory imports protects
    first binding. A manager replacement or enrollment identity change requires
    an explicit future lifecycle operation, not automatic hostname reassignment.
    """
    identity(agent_id)
    asset = device(db, org, host)
    if asset.wazuh_agent_id not in (None, agent_id):
        raise AgentInventoryError("Agent name is already bound to another ID; inventory retained")
    previous = db.scalar(select(Asset.id).where(
        Asset.organization_id == org, Asset.wazuh_agent_id == agent_id
    ))
    if previous is not None and previous != asset.id:
        raise AgentInventoryError("Agent ID is already bound to another name; inventory retained")
    if asset.wazuh_agent_id is None:
        asset.wazuh_agent_id = agent_id
        db.flush()
    return asset


def add_findings(db: Session, org: UUID, rows: list[tuple[str, str, str]]) -> int:
    inserted = 0
    for host, identifier, title in rows:
        asset = device(db, org, host)
        cve = db.scalar(select(CveRecord).where(CveRecord.cve_id == identifier))
        if not cve:
            cve = CveRecord(cve_id=identifier)
            db.add(cve)
            db.flush()
        finding = db.scalar(
            select(Vulnerability).where(
                Vulnerability.organization_id == org, Vulnerability.cve_record_id == cve.id
            )
        )
        if not finding:
            finding = Vulnerability(
                organization_id=org,
                cve_record_id=cve.id,
                title=title,
                human_id=f"VULN-{uuid4().hex[:12].upper()}",
            )
            db.add(finding)
            db.flush()
        if (
            db.scalar(
                select(AssetVulnerability.id).where(
                    AssetVulnerability.asset_id == asset.id,
                    AssetVulnerability.vulnerability_id == finding.id,
                )
            )
            is None
        ):
            db.add(
                AssetVulnerability(
                    asset_id=asset.id,
                    vulnerability_id=finding.id,
                    exposure=asset.exposure,
                    asset_criticality=asset.criticality,
                    status="open",
                )
            )
            inserted += 1
    return inserted

