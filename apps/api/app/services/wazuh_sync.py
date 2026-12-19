"""Poll recent Wazuh indexer alerts into existing SOC alert references.

The indexer request finishes before a database transaction opens. A failed poll
does not delete alerts already stored. New rows stay in the neutral triage
status and do not open incidents.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TypedDict

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.db import SessionLocal
from app.integrations.wazuh.alerts import normalize_hits
from app.integrations.wazuh.client import HttpxWazuhClient
from app.integrations.wazuh.errors import WazuhError
from app.integrations.wazuh.models import NormalizedWazuhAlert, WazuhAlertClient
from app.models.integration import Integration, IntegrationSyncRun, LocalAlertCheckpoint, SyncState
from app.models.soc import AlertReference
from app.models.organization import Organization
from app.models.assets import Asset
from app.services.local_inventory import device
from app.services.local_reports import HOST
from app.workers.lock import SyncLock

logger = logging.getLogger(__name__)

INTEGRATION_NAME = "wazuh"
_CATALOG_NAME = "Wazuh"
_NEUTRAL_STATUS = "new"
_UNSCORED_SEVERITY = "not_assigned"
SessionFactory = Callable[[], Session]


class WazuhSyncResult(TypedDict):
    status: str
    reason: str | None
    run_id: str | None
    received_count: int
    inserted_count: int
    duplicate_count: int
    skipped_count: int
    malformed_count: int


def sync_wazuh_alerts(
    *,
    lock: SyncLock,
    session_factory: SessionFactory = SessionLocal,
    client: WazuhAlertClient | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> WazuhSyncResult:
    """Ingest one bounded lookback window. Disabled mode performs no I/O."""
    runtime = settings or get_settings()
    if not runtime.wazuh_enabled:
        return _result("skipped", "disabled")
    try:
        token = lock.acquire()
    except Exception:
        logger.error("wazuh alert sync lock unavailable")
        return _result("failed", "lock_unavailable")
    if token is None:
        return _result("skipped", "lock_held")
    owns_client = client is None
    wazuh = client
    started = time.monotonic()
    try:
        wazuh = client or HttpxWazuhClient(runtime)
        moment = now or datetime.now(UTC)
        result = (_run_local_window(session_factory, wazuh, runtime, moment)
                  if runtime.is_local_live() else _run(session_factory, wazuh, runtime, moment))
    finally:
        if owns_client and wazuh is not None:
            wazuh.close()
        try:
            lock.release(token)
        except Exception:
            logger.error("wazuh alert sync lock release failed")
    logger.info(
        "wazuh alert sync status=%s reason=%s received=%s inserted=%s duration_ms=%s",
        result["status"],
        result["reason"],
        result["received_count"],
        result["inserted_count"],
        int((time.monotonic() - started) * 1000),
    )
    return result


def _run(
    session_factory: SessionFactory,
    client: WazuhAlertClient,
    settings: Settings,
    moment: datetime,
) -> WazuhSyncResult:
    if not _configured(settings):
        run_id = _record(
            session_factory,
            status="skipped",
            moment=moment,
            summary="not_configured",
        )
        return _result("skipped", "not_configured", run_id=run_id)
    since = moment - timedelta(minutes=settings.wazuh_lookback())
    try:
        page = client.search(since=since, limit=settings.wazuh_alert_cap())
    except WazuhError as exc:
        logger.error("wazuh alert sync failed reason=%s", exc.reason)
        run_id = _record(
            session_factory,
            status="failed",
            moment=moment,
            summary=exc.reason,
        )
        return _result("failed", exc.reason, run_id=run_id)
    except Exception:
        logger.error("wazuh alert sync failed reason=source_error")
        run_id = _record(
            session_factory,
            status="failed",
            moment=moment,
            summary="source_error",
        )
        return _result("failed", "source_error", run_id=run_id)

    alerts, malformed = normalize_hits(page.hits)
    malformed += page.omitted
    unique, collapsed = _collapse(alerts)
    try:
        inserted, existing = _persist(session_factory, unique, moment)
    except WazuhError as exc:
        run_id = _record(
            session_factory,
            status="failed",
            moment=moment,
            received=len(page.hits) + page.omitted,
            malformed=malformed,
            summary=exc.reason,
        )
        return _result(
            "failed",
            exc.reason,
            run_id=run_id,
            received=len(page.hits) + page.omitted,
            malformed=malformed,
        )
    received = len(page.hits) + page.omitted
    skipped = max(page.total - received, 0)
    duplicate = collapsed + existing
    status = "partial" if malformed or skipped else "completed"
    summary = (
        f"received={received} inserted={inserted} duplicate={duplicate} "
        f"skipped={skipped} malformed={malformed}"
    )
    run_id = _record(
        session_factory,
        status=status,
        moment=moment,
        received=received,
        inserted=inserted,
        duplicate=duplicate,
        skipped=skipped,
        malformed=malformed,
        summary=summary,
    )
    return _result(
        status,
        None,
        run_id=run_id,
        received=received,
        inserted=inserted,
        duplicate=duplicate,
        skipped=skipped,
        malformed=malformed,
    )


def _utc(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _millisecond(moment):
    return moment.replace(microsecond=moment.microsecond // 1000 * 1000)


def _run_local_window(session_factory, client, settings, moment):
    """One bounded page per poll, including durable outage catch-up and overlap.

    The Postgres transaction lock also fences expired Valkey leases. A crash or
    failed fetch/write leaves the previous window position intact. No checkpoint
    is created for Demo, and completed windows never imply index retention.
    """
    if not _configured(settings):
        return _run(session_factory, client, settings, moment)
    session = session_factory()
    try:
        if not session.scalar(text("SELECT pg_try_advisory_xact_lock(18882146)")):
            return _result("skipped", "lock_held")
        org = session.scalars(select(Organization).where(Organization.data_origin == "operator")).one()
        integration = session.scalar(select(Integration).where(Integration.organization_id == org.id, Integration.name == _CATALOG_NAME))
        if integration is None:
            raise WazuhError("not_configured")
        source_key = hashlib.sha256(json.dumps([settings.wazuh_indexer_url.rstrip("/"),
            settings.wazuh_username, settings.wazuh_alert_index, "alert-window-v1"]).encode()).hexdigest()
        cp = session.get(LocalAlertCheckpoint, org.id)
        moment = _millisecond(_utc(moment))
        overlap = timedelta(minutes=settings.wazuh_lookback())
        after = None
        if cp is not None and cp.source_key == source_key:
            if cp.window_start is not None:
                lower, upper = _utc(cp.window_start), _utc(cp.window_end)
                if (cp.after_ms is None) != (cp.after_id is None):
                    raise WazuhError("malformed_response")
                if cp.after_ms is not None:
                    after = (cp.after_ms, cp.after_id)
            else:
                if moment <= _utc(cp.window_end):
                    return _result("skipped", "clock_not_advanced")
                lower, upper = _utc(cp.window_end) - overlap, moment
        else:
            lower, upper = moment - overlap, moment
        cap = settings.wazuh_alert_cap()
        page = client.search_window(since=lower, until=upper, limit=cap, after=after)
        alerts, malformed = normalize_hits(page.hits)
        if malformed or page.omitted:
            raise WazuhError("malformed_response")
        unique, collapsed = _collapse(alerts)
        inserted, existing = _persist_rows(session, unique, moment, integration)
        partial = len(page.hits) == cap
        if cp is None:
            cp = LocalAlertCheckpoint(organization_id=org.id)
            session.add(cp)
        cp.source_key = source_key
        cp.window_start = lower if partial else None
        cp.window_end = upper
        cp.after_ms, cp.after_id = page.hits[-1]["sort"] if partial else (None, None)
        status = "partial" if partial else "completed"
        run = IntegrationSyncRun(integration=INTEGRATION_NAME, status=status, started_at=moment,
            finished_at=datetime.now(UTC), received_count=len(page.hits), inserted_count=inserted,
            duplicate_count=collapsed + existing, skipped_count=0, malformed_count=0,
            summary="Continuation saved; next poll resumes alert window" if partial else "Alert window exhausted; next poll catches up with overlap")
        assert integration.sync_state is not None
        integration.sync_state.cursor_label = "alert continuation" if partial else "alert window exhausted"
        if partial:
            integration.sync_state.freshness = "partial"
        session.add(run)
        session.flush()
        run_id = str(run.id)
        session.commit()
        return _result(status, None, run_id=run_id, received=len(page.hits), inserted=inserted, duplicate=collapsed + existing)
    except Exception as error:
        session.rollback()
        reason = error.reason if isinstance(error, WazuhError) else "source_or_persist_failed"
        run_id = _record(session_factory, status="failed", moment=moment, summary=reason)
        return _result("failed", reason, run_id=run_id)
    finally:
        session.close()


def _configured(settings: Settings) -> bool:
    return bool(
        (settings.wazuh_indexer_url or "").strip()
        and (settings.wazuh_username or "").strip()
        and (settings.wazuh_password or "").strip()
    )


def _collapse(
    alerts: tuple[NormalizedWazuhAlert, ...],
) -> tuple[tuple[NormalizedWazuhAlert, ...], int]:
    chosen: dict[str, NormalizedWazuhAlert] = {}
    collapsed = 0
    for alert in alerts:
        if alert.source_alert_id in chosen:
            collapsed += 1
        chosen[alert.source_alert_id] = alert
    return tuple(chosen.values()), collapsed


def _persist(
    session_factory: SessionFactory,
    alerts: tuple[NormalizedWazuhAlert, ...],
    moment: datetime,
) -> tuple[int, int]:
    session = session_factory()
    try:
        inserted, existing = _persist_rows(session, alerts, moment)
        session.commit()
        return inserted, existing
    except WazuhError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        logger.error("wazuh alert persist failed")
        raise WazuhError("persist_failed") from None
    finally:
        session.close()


def _persist_rows(session, alerts, moment, integration=None):
    integration = integration or session.scalar(select(Integration).where(Integration.name == _CATALOG_NAME))
    if integration is None:
        raise WazuhError("not_configured")
    identifiers = [alert.source_alert_id for alert in alerts]
    existing = {}
    if identifiers:
        existing = {
            row.wazuh_alert_id: row
            for row in session.scalars(
                select(AlertReference).where(
                    AlertReference.organization_id == integration.organization_id,
                    AlertReference.wazuh_alert_id.in_(identifiers),
                )
            ).all()
        }
    for alert in alerts:
        record = existing.get(alert.source_alert_id)
        if record is not None and record.data_origin == INTEGRATION_NAME:
            _recover_metadata(record, alert, moment)
    fresh = [alert for alert in alerts if alert.source_alert_id not in existing]
    human_ids = _allocate_ids(session, len(fresh))
    for human_id, alert in zip(human_ids, fresh, strict=True):
        record = _row(integration, human_id, alert, moment)
        if (
            os.getenv("AEGIS_LOCAL_LIVE") == "1"
            and alert.agent_id
            and alert.agent_id != "000"
            and alert.agent_name
            and HOST.fullmatch(alert.agent_name)
        ):
            session.execute(text("SELECT pg_advisory_xact_lock(18882143)"))
            org = integration.organization_id
            host = alert.agent_name.lower()
            named = session.scalar(select(Asset).where(Asset.organization_id == org, Asset.hostname == host))
            bound = session.scalar(select(Asset).where(Asset.organization_id == org, Asset.wazuh_agent_id == alert.agent_id))
            if (named is None or named.wazuh_agent_id in (None, alert.agent_id)) and (bound is None or bound.hostname == host):
                asset = device(session, org, host, alert.observed_at)
                record.asset_id = asset.id
        session.add(record)
    _mark_connected(integration, moment)
    return len(fresh), len(alerts) - len(fresh)


def _recover_metadata(
    record: AlertReference, alert: NormalizedWazuhAlert, moment: datetime
) -> None:
    """Fill missing source fields without changing analyst triage or identity."""
    changed = False
    for field, value in (
        ("source_rule_id", alert.rule_id),
        ("source_rule_level", alert.rule_level),
        ("source_agent_id", alert.agent_id),
        ("source_agent_name", alert.agent_name),
        ("source_manager_name", alert.manager_name),
        ("source_decoder", alert.decoder_name),
        ("source_src_ip", alert.source_ip),
        ("source_dst_ip", alert.destination_ip),
        ("source_username", alert.username),
        ("rule_groups", list(alert.groups)),
        ("attack_technique_ids", list(alert.technique_ids)),
        ("attack_tactics", list(alert.tactics)),
    ):
        if getattr(record, field) in (None, "", []) and value not in (None, "", []):
            setattr(record, field, value)
            changed = True
    if record.summary == "Wazuh security alert" and alert.description != record.summary:
        record.summary = alert.description
        changed = True
    if changed:
        record.source_fetched_at = moment


def _row(
    integration: Integration,
    human_id: str,
    alert: NormalizedWazuhAlert,
    moment: datetime,
) -> AlertReference:
    return AlertReference(
        organization_id=integration.organization_id,
        human_id=human_id,
        wazuh_alert_id=alert.source_alert_id,
        severity=_UNSCORED_SEVERITY,
        status=_NEUTRAL_STATUS,
        summary=alert.description,
        telemetry_source=INTEGRATION_NAME,
        observed_at=alert.observed_at,
        data_origin=INTEGRATION_NAME,
        source_rule_id=alert.rule_id,
        source_rule_level=alert.rule_level,
        source_agent_id=alert.agent_id,
        source_agent_name=alert.agent_name,
        source_manager_name=alert.manager_name,
        source_decoder=alert.decoder_name,
        source_src_ip=alert.source_ip,
        source_dst_ip=alert.destination_ip,
        source_username=alert.username,
        source_fetched_at=moment,
        rule_groups=list(alert.groups),
        attack_technique_ids=list(alert.technique_ids),
        attack_tactics=list(alert.tactics),
    )


def _mark_connected(integration: Integration, moment: datetime) -> None:
    integration.status = "configured"
    integration.auth_state = "Server credentials configured"
    state = integration.sync_state
    if state is None:
        state = SyncState(integration_id=integration.id, freshness="healthy")
        integration.sync_state = state
    state.freshness = "healthy"
    state.last_success_at = moment
    state.cursor_label = "lookback"


def _allocate_ids(session: Session, count: int) -> list[str]:
    if count == 0:
        return []
    existing = session.scalars(
        select(AlertReference.human_id).where(AlertReference.human_id.like("AL-%"))
    ).all()
    highest = 0
    for value in existing:
        suffix = value.rsplit("-", maxsplit=1)[-1]
        if suffix.isdigit():
            highest = max(highest, int(suffix))
    return [f"AL-{highest + offset:04d}" for offset in range(1, count + 1)]


def _record(
    session_factory: SessionFactory,
    *,
    status: str,
    moment: datetime,
    received: int = 0,
    inserted: int = 0,
    duplicate: int = 0,
    skipped: int = 0,
    malformed: int = 0,
    summary: str,
) -> str | None:
    session = session_factory()
    try:
        run = IntegrationSyncRun(
            integration=INTEGRATION_NAME,
            status=status,
            started_at=moment,
            finished_at=datetime.now(UTC),
            received_count=received,
            inserted_count=inserted,
            duplicate_count=duplicate,
            skipped_count=skipped,
            malformed_count=malformed,
            summary=summary[:500],
        )
        session.add(run)
        session.commit()
        return str(run.id)
    except Exception:
        session.rollback()
        logger.error("wazuh alert sync run record failed")
        return None
    finally:
        session.close()


def _result(
    status: str,
    reason: str | None,
    *,
    run_id: str | None = None,
    received: int = 0,
    inserted: int = 0,
    duplicate: int = 0,
    skipped: int = 0,
    malformed: int = 0,
) -> WazuhSyncResult:
    return {
        "status": status,
        "reason": reason,
        "run_id": run_id,
        "received_count": received,
        "inserted_count": inserted,
        "duplicate_count": duplicate,
        "skipped_count": skipped,
        "malformed_count": malformed,
    }
