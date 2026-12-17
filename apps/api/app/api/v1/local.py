"""Routes mounted only by the private local Live deployment."""

import csv
import os
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import CurrentPrincipal, DbSession, RequireCsrf, require_permissions, require_roles
from app.api.errors import ApiError
from app.core.config import get_settings
from app.models.assets import Asset, AssetHealthObservation
from app.models.identity import User
from app.models.integration import IntegrationSyncRun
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
