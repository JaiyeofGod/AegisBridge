"""Routes mounted only by the private local Live deployment."""

import csv
import hashlib
import json
import os
from datetime import UTC, date, datetime, timedelta
from decimal import InvalidOperation
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy import func, select

from app.api.deps import CurrentPrincipal, DbSession, RequireCsrf, require_permissions, require_roles
from app.api.errors import ApiError
from app.core.config import get_settings
from app.models.assets import Asset, AssetHealthObservation
from app.models.identity import User
from app.models.integration import IntegrationSyncRun
from app.models.local_security import LocalNetworkEvent, LocalOsvReference, LocalRuleValidation, LocalSnapshotImport
from app.models.soc import AlertReference
from app.models.vulnerability import AssetVulnerability, SsvcAssessment, Vulnerability
from app.services import local_detections, local_intelligence, local_network
from app.services.audit_write import record_audit_event
from app.services.local_inventory import add_findings
from app.services.local_reports import parse_report

router = APIRouter(prefix="/api/v1/local")


class Report(BaseModel):
    content: str = Field(min_length=1, max_length=2000000)


@router.post(
    "/findings",
    dependencies=[
        Depends(require_roles("Administrator")),
        Depends(require_permissions("vulnerability.manage")),
    ],
)
def submit(body: Report, session: DbSession, principal: RequireCsrf) -> dict[str, int]:
    try:
        rows = parse_report(body.content)
    except (csv.Error, ValueError, RecursionError):
        raise ApiError(
            422, "invalid_report", "Check the hostnames, CVEs and report format."
        ) from None
    user = session.get(User, principal.user_id)
    if not user or user.organization.data_origin != "operator":
        raise ApiError(403, "forbidden", "Local operator required.")
    count = add_findings(session, user.organization_id, rows)
    record_audit_event(
        session,
        organization_id=user.organization_id,
        action="FINDINGS_IMPORT",
        object_type="vulnerability",
        object_id="local-import",
        result="success",
        actor_user_id=user.id,
        actor_label=user.human_id,
        detail=f"New asset findings: {count}",
    )
    session.commit()
    return {"added": count, "unique": len(rows)}


@router.get("/status", dependencies=[Depends(require_permissions("asset.read"))])
def status(session: DbSession) -> dict[str, str | bool]:
    settings = get_settings()
    state = "Wazuh disabled"
    if settings.wazuh_enabled:
        latest = session.scalar(
            select(IntegrationSyncRun)
            .where(IntegrationSyncRun.integration == "wazuh")
            .order_by(IntegrationSyncRun.started_at.desc())
            .limit(1)
        )
        state = "Awaiting first Wazuh poll"
        if latest:
            if as_utc(latest.started_at) < datetime.now(UTC) - timedelta(minutes=12):
                state = "Wazuh updates overdue"
            else:
                state = f"Wazuh poll {latest.status}"
        for kind, enabled in (
            ("agents", os.getenv("LOCAL_MANAGER") or os.getenv("LOCAL_MONITORING") == "true"),
            ("findings", os.getenv("LOCAL_FINDINGS") == "true"),
        ):
            if enabled:
                run = session.scalar(
                    select(IntegrationSyncRun)
                    .where(IntegrationSyncRun.integration == kind)
                    .order_by(IntegrationSyncRun.started_at.desc())
                    .limit(1)
                )
                result = "pending" if not run else run.status
                if run and as_utc(run.started_at) < datetime.now(UTC) - timedelta(minutes=12):
                    result = "overdue"
                state += f" · {kind} {result}"
    return {"monitoring": state, "feeds": settings.vulnerability_sync_enabled}


def as_utc(stamp: datetime) -> datetime:
    return stamp.replace(tzinfo=UTC) if stamp.tzinfo is None else stamp


class MonitoringPoll(BaseModel):
    source: str
    state: str
    latest_result: str | None = None
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    last_completed_at: datetime | None = None
    received_count: int = 0
    inserted_count: int = 0


class HealthObservation(BaseModel):
    observed_at: datetime
    status: str


def operator(session, principal):
    user = session.get(User, principal.user_id)
    if not user or user.organization.data_origin != "operator":
        raise ApiError(403, "forbidden", "Local operator required.")
    return user


@router.get("/monitoring", dependencies=[Depends(require_permissions("asset.read"))])
def monitoring(session: DbSession, principal: CurrentPrincipal) -> list[MonitoringPoll]:
    operator(session, principal)
    settings = get_settings()
    now = datetime.now(UTC)
    sources = (
        ("wazuh", settings.wazuh_enabled),
        ("agents", settings.wazuh_enabled and bool(os.getenv("LOCAL_MANAGER") or os.getenv("LOCAL_MONITORING") == "true")),
        ("findings", settings.wazuh_enabled and os.getenv("LOCAL_FINDINGS") == "true"),
    )
    result = []
    for kind, enabled in sources:
        query = select(IntegrationSyncRun).where(IntegrationSyncRun.integration == kind)
        latest = session.scalar(query.order_by(IntegrationSyncRun.started_at.desc()).limit(1))
        success = session.scalar(query.where(IntegrationSyncRun.status.in_(("completed", "partial"))).order_by(IntegrationSyncRun.finished_at.desc()).limit(1))
        completed = session.scalar(query.where(IntegrationSyncRun.status == "completed").order_by(IntegrationSyncRun.finished_at.desc()).limit(1))
        state = "disabled" if not enabled else "pending"
        if enabled and latest:
            state = "overdue" if as_utc(latest.started_at) < now - timedelta(minutes=12) else latest.status
        # No source URLs, continuation keys, credentials, or raw error payloads.
        result.append(MonitoringPoll(
            source=kind, state=state, latest_result=latest.status if latest else None,
            last_attempt_at=as_utc(latest.started_at) if latest else None,
            last_success_at=as_utc(success.finished_at) if success and success.finished_at else None,
            last_completed_at=as_utc(completed.finished_at) if completed and completed.finished_at else None,
            received_count=latest.received_count if latest else 0,
            inserted_count=latest.inserted_count if latest else 0,
        ))
    return result


@router.get("/assets/{asset_id}/health", dependencies=[Depends(require_permissions("asset.read"))])
def health(asset_id: str, session: DbSession, principal: CurrentPrincipal) -> list[HealthObservation]:
    user = operator(session, principal)
    asset = session.scalar(select(Asset).where(Asset.human_id == asset_id, Asset.organization_id == user.organization_id))
    if asset is None:
        raise ApiError(404, "not_found", "Asset not found.")
    rows = session.scalars(select(AssetHealthObservation).where(
        AssetHealthObservation.asset_id == asset.id
    ).order_by(AssetHealthObservation.observed_at.desc()).limit(100)).all()
    return [HealthObservation(observed_at=as_utc(row.observed_at), status=row.status) for row in rows]



# Phase 4–6 local metadata routes. All mutations require administrator approval
# through the local session and CSRF token; Demo never mounts this router.


def audit_local(session, user, action, kind, object_id, detail):
    record_audit_event(
        session, organization_id=user.organization_id, action=action,
        object_type=kind, object_id=object_id, result="success",
        actor_user_id=user.id, actor_label=user.human_id, detail=detail,
    )


class NetworkImport(BaseModel):
    source: Literal["neighbors", "suricata", "dhcp"]
    sensor: str = Field(min_length=1, max_length=64)
    interface: str = Field(min_length=1, max_length=64)
    subnet: str = Field(min_length=1, max_length=43)
    authorized: StrictBool
    content: str = Field(min_length=1, max_length=2_000_000)


@router.post("/network/import", dependencies=[Depends(require_roles("Administrator")), Depends(require_permissions("asset.read"))])
def network_import(body: NetworkImport, session: DbSession, principal: RequireCsrf):
    user = operator(session, principal)
    if not body.authorized:
        raise ApiError(403, "forbidden", "Explicit network authorization required.")
    now = datetime.now(UTC)
    try:
        events, skipped = local_network.parse(body.source, body.sensor, body.interface, body.subnet, body.content, now)
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        raise ApiError(422, "invalid_report", "Check the approved subnet, timestamps and passive report format.") from None
    added = local_network.import_events(session, user.organization_id, events, now)
    audit_local(session, user, "NETWORK_METADATA_IMPORT", "network", body.source,
                f"Added {added}; unique {len(events)}; skipped {skipped}.")
    session.commit()
    return {"added": added, "unique": len(events), "skipped": skipped}


@router.get("/network/observations", dependencies=[Depends(require_permissions("asset.read"))])
def network_observations(session: DbSession, principal: CurrentPrincipal):
    user = operator(session, principal)
    now = datetime.now(UTC)
    events = local_network.recent_events(session, user.organization_id, now)
    counts = dict(session.execute(select(LocalNetworkEvent.kind, func.count())
        .where(LocalNetworkEvent.organization_id == user.organization_id,
               LocalNetworkEvent.observed_at >= now - local_network.RETENTION)
        .group_by(LocalNetworkEvent.kind)).all())
    return {"retention_days": 30, "scope": "passive_selected_metadata", "counts": counts,
            "items": [{
                "id": str(row.id), "source": row.source, "sensor": row.sensor, "interface": row.interface,
                "subnet": row.subnet, "kind": row.kind, "observed_at": row.observed_at,
                "local_address": row.local_address, "peer_address": row.peer_address, "protocol": row.protocol,
                "rule_id": row.rule_id, "sensor_level": row.rule_level,
                "packet_count": row.packet_count, "byte_count": row.byte_count,
                "device_identity": "discovered_not_managed",
                "review_rules": local_detections.classify({"source": row.source, "kind": row.kind,
                    "rule_level": row.rule_level, "protocol": row.protocol}),
            } for row in events]}


@router.get("/business-services", dependencies=[Depends(require_permissions("asset.read"))])
def business_services(session: DbSession, principal: CurrentPrincipal):
    from app.models.organization import BusinessProcess
    user = operator(session, principal)
    rows = session.scalars(select(BusinessProcess).where(
        BusinessProcess.organization_id == user.organization_id).order_by(BusinessProcess.name).limit(500)).all()
    return {"items": [{"id": str(row.id), "name": row.name, "description": row.description} for row in rows]}



@router.get("/network/devices", dependencies=[Depends(require_permissions("asset.read"))])
def network_devices(session: DbSession, principal: CurrentPrincipal):
    user = operator(session, principal)
    # Latest cached observation per sensor/interface/address, not a managed asset.
    event = LocalNetworkEvent
    recent = select(event).where(event.organization_id == user.organization_id,
        event.kind == "discovered", event.observed_at >= datetime.now(UTC) - local_network.RETENTION
    ).distinct(event.sensor, event.interface, event.subnet, event.local_address).order_by(
        event.sensor, event.interface, event.subnet, event.local_address, event.observed_at.desc()
    ).subquery()
    from sqlalchemy.orm import aliased
    device = aliased(LocalNetworkEvent, recent)
    rows = session.scalars(select(device).order_by(device.observed_at.desc()).limit(500)).all()
    return {"items": [{"ip": row.local_address, "mac_address": row.mac_address,
        "state": row.neighbor_state, "sensor": row.sensor, "interface": row.interface,
        "subnet": row.subnet, "last_observed": row.observed_at,
        "identity": "discovered_not_managed"} for row in rows]}



class SnapshotImport(BaseModel):
    source: Literal["nvd", "kev", "epss", "osv"]
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_date: date
    content: str = Field(min_length=1, max_length=2_000_000)


@router.post("/intelligence/import", dependencies=[Depends(require_roles("Administrator")), Depends(require_permissions("vulnerability.manage"))])
def intelligence_import(body: SnapshotImport, session: DbSession, principal: RequireCsrf):
    user = operator(session, principal)
    try:
        matched = local_intelligence.import_snapshot(session, user.organization_id, body.source,
            body.content.encode("utf-8"), body.sha256, body.source_date, datetime.now(UTC))
    except (ValueError, TypeError, KeyError, InvalidOperation, csv.Error, RecursionError, OverflowError):
        session.rollback()
        raise ApiError(422, "invalid_snapshot", "Snapshot verification failed; previous facts retained.") from None
    audit_local(session, user, "OFFLINE_INTELLIGENCE_IMPORT", "snapshot", body.source, f"Matched {matched} tracked CVEs.")
    session.commit()
    return {"matched": matched, "source": body.source, "source_date": body.source_date}


@router.get("/intelligence/snapshots", dependencies=[Depends(require_permissions("vulnerability.read"))])
def intelligence_snapshots(session: DbSession, principal: CurrentPrincipal):
    user = operator(session, principal)
    results = []
    for source in sorted(local_intelligence.SOURCES):
        row = session.scalar(select(LocalSnapshotImport).where(LocalSnapshotImport.organization_id == user.organization_id,
            LocalSnapshotImport.source == source).order_by(LocalSnapshotImport.source_date.desc(),
            LocalSnapshotImport.imported_at.desc()).limit(1))
        results.append({"source": source, "state": "missing" if row is None else local_intelligence.freshness(row, datetime.now(UTC).date()),
                        "source_date": row.source_date if row else None, "imported_at": row.imported_at if row else None,
                        "sha256": row.sha256 if row else None, "rows": row.row_count if row else None,
                        "matched": row.matched_count if row else None})
    return results


@router.get("/detections", dependencies=[Depends(require_permissions("detection.read"))])
def detection_catalog(session: DbSession, principal: CurrentPrincipal):
    user = operator(session, principal)
    pack = local_detections.digest(local_detections.RULES)
    row = session.scalar(select(LocalRuleValidation).where(LocalRuleValidation.organization_id == user.organization_id,
        LocalRuleValidation.pack_sha256 == pack))
    return {"version": local_detections.VERSION, "pack_sha256": pack, "rules": local_detections.RULES,
            "validation": None if row is None else {"kind": "synthetic_metadata_fixtures",
                "fixture_sha256": row.fixture_sha256, "passed": row.passed_count, "total": row.case_count,
                "validated_at": row.validated_at}, "deployed": False}


@router.post("/detections/validate", dependencies=[Depends(require_roles("Administrator")), Depends(require_permissions("detection.manage"))])
def detection_validate(session: DbSession, principal: RequireCsrf):
    user = operator(session, principal)
    result = local_detections.record_validation(session, user.organization_id)
    audit_local(session, user, "DETECTION_FIXTURE_VALIDATION", "detection_pack", local_detections.VERSION,
                f"Passed {result['passed_count']} of {result['case_count']} synthetic fixtures.")
    session.commit()
    return result


@router.get("/detections/review", dependencies=[Depends(require_permissions("alert.read")), Depends(require_permissions("detection.read"))])
def detection_review(session: DbSession, principal: CurrentPrincipal):
    user = operator(session, principal)
    alerts = session.scalars(select(AlertReference).where(AlertReference.organization_id == user.organization_id,
        AlertReference.data_origin == "wazuh").order_by(AlertReference.observed_at.desc()).limit(100)).all()
    return {"scope": "latest_100_wazuh_references", "rule_pack_version": local_detections.VERSION,
            "items": [{"alert_id": row.human_id, "status": row.status, "observed_at": row.observed_at,
                       "review_rules": local_detections.classify({"source": "wazuh",
                           "attack_technique": row.attack_technique_ids or []})} for row in alerts]}


class TriageDecision(BaseModel):
    status: Literal["new", "in_review", "resolved", "dismissed"]
    severity: Literal["not_assigned", "low", "medium", "high", "critical"]
    rationale: str = Field(min_length=3, max_length=2000)


@router.post("/alerts/{alert_id}/triage", dependencies=[Depends(require_roles("Administrator")), Depends(require_permissions("alert.read"))])
def triage_alert(alert_id: str, body: TriageDecision, session: DbSession, principal: RequireCsrf):
    user = operator(session, principal)
    row = session.scalar(select(AlertReference).where(AlertReference.organization_id == user.organization_id,
        AlertReference.human_id == alert_id, AlertReference.data_origin == "wazuh").with_for_update())
    if row is None:
        raise ApiError(404, "not_found", "Local alert not found.")
    if not body.rationale.strip() or not body.rationale.isprintable():
        raise ApiError(422, "validation_error", "Provide a printable review rationale.")
    row.status, row.severity = body.status, body.severity
    audit_local(session, user, "ALERT_TRIAGE_DECISION", "alert", alert_id,
                f"{body.status}; {body.severity}; {body.rationale}")
    session.commit()
    return {"id": alert_id, "status": body.status, "severity": body.severity}


class SsvcDecision(BaseModel):
    asset_id: str = Field(min_length=1, max_length=32)
    decision: Literal["track", "track_star", "attend", "act", "pending_review"]
    rationale: str = Field(min_length=3, max_length=2000)


@router.post("/vulnerabilities/{vulnerability_id}/ssvc", dependencies=[Depends(require_roles("Administrator")), Depends(require_permissions("vulnerability.manage"))])
def assess_ssvc(vulnerability_id: str, body: SsvcDecision, session: DbSession, principal: RequireCsrf):
    user = operator(session, principal)
    row = session.scalar(select(AssetVulnerability).join(Vulnerability, AssetVulnerability.vulnerability_id == Vulnerability.id).join(Asset, AssetVulnerability.asset_id == Asset.id).where(
        Vulnerability.organization_id == user.organization_id, Asset.organization_id == user.organization_id,
        Vulnerability.human_id == vulnerability_id, Asset.human_id == body.asset_id).with_for_update(of=AssetVulnerability))
    if row is None:
        raise ApiError(404, "not_found", "Local finding and asset not found.")
    if not body.rationale.strip() or not body.rationale.isprintable():
        raise ApiError(422, "validation_error", "Provide a printable analyst rationale.")
    # Explicit human approval only; no automatic score or remediation action.
    session.add(SsvcAssessment(asset_vulnerability_id=row.id, decision=body.decision, rationale=body.rationale))
    audit_local(session, user, "SSVC_ANALYST_DECISION", "vulnerability", vulnerability_id,
                f"Asset {body.asset_id}; decision {body.decision}.")
    session.commit()
    return {"vulnerability_id": vulnerability_id, "asset_id": body.asset_id, "decision": body.decision}


@router.get("/intelligence/osv", dependencies=[Depends(require_permissions("vulnerability.read"))])
def osv_references(session: DbSession, principal: CurrentPrincipal):
    user = operator(session, principal)
    rows = session.scalars(select(LocalOsvReference).where(
        LocalOsvReference.organization_id == user.organization_id
    ).order_by(LocalOsvReference.modified_at.desc()).limit(100)).all()
    return {"scope": "CVE alias references only; package applicability not inferred",
            "items": [{"advisory_id": row.advisory_id, "cve_id": row.cve_id,
                       "modified_at": row.modified_at, "withdrawn_at": row.withdrawn_at,
                       "snapshot_sha256": row.snapshot_sha256} for row in rows]}


@router.get("/network/summary", dependencies=[Depends(require_permissions("asset.read"))])
def network_summary(session: DbSession, principal: CurrentPrincipal):
    user = operator(session, principal)
    cutoff = datetime.now(UTC) - timedelta(hours=24)
    query = select(LocalNetworkEvent.source, LocalNetworkEvent.kind, LocalNetworkEvent.rule_id, func.count()).where(
        LocalNetworkEvent.organization_id == user.organization_id,
        LocalNetworkEvent.observed_at >= cutoff,
    ).group_by(LocalNetworkEvent.source, LocalNetworkEvent.kind, LocalNetworkEvent.rule_id)
    rows = session.execute(query).all()
    count = session.scalar(select(func.count(func.distinct(LocalNetworkEvent.local_address))).where(
        LocalNetworkEvent.organization_id == user.organization_id, LocalNetworkEvent.observed_at >= cutoff))
    return {"window_hours": 24, "observed_addresses": count,
            "observations": [{"source": source, "kind": kind, "rule_or_dns_code": code, "count": total}
                             for source, kind, code, total in rows],
            "limitations": "Observed metadata only; not a complete network inventory or evidence of compromise."}


class SigmaEventExport(BaseModel):
    source: Literal["wazuh", "suricata"]
    authorized: StrictBool


@router.post("/detections/events/export", dependencies=[Depends(require_permissions("alert.read", "asset.read", "detection.read"))])
def export_detection_events(body: SigmaEventExport, session: DbSession, principal: RequireCsrf):
    """Export recent selected metadata in the offline matcher input format."""
    user = operator(session, principal)
    if not body.authorized:
        raise ApiError(403, "forbidden", "Explicit local export authorization required.")
    now = datetime.now(UTC)
    start = now - timedelta(hours=24)
    if body.source == "wazuh":
        rows = session.scalars(select(AlertReference).where(
            AlertReference.organization_id == user.organization_id,
            AlertReference.data_origin == "wazuh",
            AlertReference.observed_at >= start, AlertReference.observed_at <= now,
        ).order_by(AlertReference.observed_at.desc(), AlertReference.id.desc()).limit(1001)).all()
        def data(row):
            return {"rule_id": row.source_rule_id, "rule_level": row.source_rule_level,
                    "attack_technique": row.attack_technique_ids or []}
    else:
        rows = session.scalars(select(LocalNetworkEvent).where(
            LocalNetworkEvent.organization_id == user.organization_id,
            LocalNetworkEvent.source == "suricata",
            LocalNetworkEvent.observed_at >= start, LocalNetworkEvent.observed_at <= now,
        ).order_by(LocalNetworkEvent.observed_at.desc(), LocalNetworkEvent.id.desc()).limit(1001)).all()
        def data(row):
            return {"kind": row.kind, "protocol": row.protocol, "rule_id": row.rule_id,
                    "rule_level": row.rule_level, "packet_count": row.packet_count, "byte_count": row.byte_count}
    if not rows:
        raise ApiError(409, "conflict", "No recent selected metadata; no evaluation sample produced.")
    # Omit absent fields, accounts, IPs, descriptions, sensor names and raw events.
    records = [{"timestamp": row.observed_at.astimezone(UTC).isoformat(),
                "logsource": {"product": body.source},
                "data": {key: value for key, value in data(row).items() if value is not None}}
               for row in reversed(rows[:1000])]
    content = json.dumps(records, sort_keys=True, separators=(",", ":"))
    if len(content.encode()) > 2_000_000:
        raise ApiError(409, "conflict", "Selected metadata exceeds export limit.")
    digest = hashlib.sha256(content.encode()).hexdigest()
    audit_local(session, user, "LOCAL_SIGMA_EVENT_EXPORT", "detection", body.source,
                f"Latest {len(records)} selected references; truncated={len(rows)>1000}; digest {digest}.")
    session.commit()
    return {"format": "sigma-events-v1", "source": body.source, "sha256": digest,
            "event_count": len(records), "window_hours": 24, "truncated": len(rows) > 1000,
            "content": content}
