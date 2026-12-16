"""Routes mounted only by the private local Live deployment."""

import csv
import os
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DbSession, RequireCsrf, require_permissions, require_roles
from app.api.errors import ApiError
from app.core.config import get_settings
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
            if latest.started_at < datetime.now(UTC) - timedelta(minutes=12):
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
                if run and run.started_at < datetime.now(UTC) - timedelta(minutes=12):
                    result = "overdue"
                state += f" · {kind} {result}"
    return {"monitoring": state, "feeds": settings.vulnerability_sync_enabled}
