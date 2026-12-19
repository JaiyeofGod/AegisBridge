"""Read-only synchronization for a single user's local Wazuh deployment."""

import hashlib
import json
import logging
import os
import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from sqlalchemy import delete, select, text

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.models.assets import AssetHealthObservation
from app.models.integration import IntegrationSyncRun, LocalFindingCheckpoint
from app.models.organization import Organization
from app.services.agent_inventory import AGENT_LIMIT, AgentInventoryError, manager_pages, monitoring_pages
from app.services.local_inventory import add_findings, bind_agent
from app.services.local_reports import CVE, HOST, parse_report

logger = logging.getLogger(__name__)


def local_tls() -> ssl.SSLContext:
    context = ssl.create_default_context()
    ca = Path("/run/aegis-ca/wazuh.pem")
    if ca.is_file():
        context.load_verify_locations(cafile=str(ca))
    return context


def endpoint(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
    ):
        raise ValueError("Expected an HTTPS origin.")
    return value.rstrip("/")


def fetch_monitoring(client: httpx.Client, *, limit: int) -> tuple[list, bool]:
    """Enumerate recent dashboard snapshots per visible agent."""
    settings = get_settings()
    base = endpoint(settings.wazuh_indexer_url or "")

    def request(composite, lower, upper):
        response = client.post(
            base + "/wazuh-monitoring-*/_search",
            auth=(settings.wazuh_username or "", settings.wazuh_password or ""),
            json={
                "size": 0,
                "query": {"bool": {
                    "filter": [{"range": {"timestamp": {"gte": lower.isoformat(), "lte": upper.isoformat()}}}],
                    "must_not": [{"term": {"id": "000"}}],
                }},
                "aggs": {"agents": {
                    "composite": composite,
                    "aggs": {"latest": {"top_hits": {
                        "size": 1, "sort": [{"timestamp": "desc"}],
                        "_source": ["id", "name", "status", "lastKeepAlive", "os.name", "os.version", "timestamp"],
                    }}},
                }},
            },
        )
        return search_payload(response)["aggregations"]["agents"]

    return monitoring_pages(request, limit=limit, moment=datetime.now(UTC))


def fetch(client: httpx.Client, kind: str, *, limit: int = 1000) -> tuple[list, bool]:
    if kind == "agents":
        if os.getenv("LOCAL_MONITORING") == "true":
            return fetch_monitoring(client, limit=limit)
        base = endpoint(os.environ["LOCAL_MANAGER"])
        login = client.post(
            base + "/security/user/authenticate",
            auth=(os.environ["LOCAL_MANAGER_USER"], os.environ["LOCAL_MANAGER_PASSWORD"]),
        )
        token = login.raise_for_status().json()["data"]["token"]

        def request(offset, size):
            response = client.get(
                base + "/agents",
                params={"limit": size, "offset": offset, "sort": "+id",
                        "select": "id,name,status,lastKeepAlive,os.name,os.version"},
                headers={"Authorization": f"Bearer {token}"},
            )
            return response.raise_for_status().json()

        return manager_pages(request, limit=limit)
    if kind != "findings":
        raise ValueError("Unknown Wazuh source.")
    return fetch_findings(client, limit=limit)


def search_payload(response):
    data = response.raise_for_status().json()
    if data.get("timed_out") or data.get("_shards", {}).get("failed", 0):
        raise ValueError("Incomplete indexer search.")
    return data


FINDINGS_LIMIT = 1000
HISTORY_LIMIT = 100


def cursor_pair(value):
    if not isinstance(value, dict) or set(value) != {"host", "cve"}:
        raise ValueError("Invalid findings cursor.")
    host, cve = value["host"], value["cve"]
    if not isinstance(host, str) or not HOST.fullmatch(host) or not isinstance(cve, str) or not CVE.fullmatch(cve):
        raise ValueError("Invalid findings key.")
    return host, cve


def fetch_findings_batch(client: httpx.Client, *, limit: int, after=None):
    """Use the indexer's actual continuation token; never advance beyond saved rows."""
    if not 1 <= limit <= FINDINGS_LIMIT:
        raise ValueError("Invalid findings limit.")
    settings = get_settings()
    base = endpoint(settings.wazuh_indexer_url or "")
    rows = []
    previous = cursor_pair(after) if after is not None else None
    # A bounded number of requests per poll, including sparse/empty pages.
    for _ in range(6):
        composite = {
            "size": min(250, limit - len(rows)),
            "sources": [
                {"host": {"terms": {"field": "agent.name"}}},
                {"cve": {"terms": {"field": "vulnerability.id"}}},
            ],
        }
        if after is not None:
            composite["after"] = after
        response = client.post(
            base + "/wazuh-states-vulnerabilities*/_search",
            auth=(settings.wazuh_username or "", settings.wazuh_password or ""),
            json={"size": 0, "query": {"prefix": {"vulnerability.id": "CVE-"}},
                  "aggs": {"findings": {"composite": composite}}},
        )
        result = search_payload(response)["aggregations"]["findings"]
        buckets = result["buckets"]
        if not isinstance(buckets, list) or len(buckets) > composite["size"]:
            raise ValueError("Unexpected findings buckets.")
        for bucket in buckets:
            host, cve = cursor_pair(bucket["key"])
            pair = (host, cve)
            if previous is not None and pair <= previous:
                raise ValueError("Non-advancing findings bucket.")
            previous = pair
            rows.append({"_source": {"agent": {"name": host}, "vulnerability": {"id": cve}}})
        cursor = result.get("after_key")
        if not buckets or cursor is None:
            return rows, None
        key = cursor_pair(cursor)
        if key < previous or (after is not None and key <= cursor_pair(after)):
            raise ValueError("Non-advancing findings cursor.")
        after, previous = cursor, key
        if len(rows) == limit:
            return rows, after
    return rows, after


def fetch_findings(client: httpx.Client, *, limit: int) -> tuple[list, bool]:
    rows, cursor = fetch_findings_batch(client, limit=limit)
    return rows, cursor is not None


def sync_findings(db, client, org, run):
    # Separate transaction-level lock serializes checkpoint readers, including
    # concurrent worker starts. Data, checkpoint and run are one transaction.
    if not db.scalar(text("SELECT pg_try_advisory_xact_lock(18882144)")):
        run.status, run.summary = "skipped", "Another findings poll is running"
        return
    settings = get_settings()
    source_key = hashlib.sha256(json.dumps([
        endpoint(settings.wazuh_indexer_url or ""), settings.wazuh_username or "",
        "wazuh-states-vulnerabilities:host-cve:v1",
    ]).encode()).hexdigest()
    checkpoint = db.get(LocalFindingCheckpoint, org.id)
    after = None
    if checkpoint and checkpoint.source_key == source_key:
        if checkpoint.after_host is not None or checkpoint.after_cve is not None:
            after = {"host": checkpoint.after_host, "cve": checkpoint.after_cve}
    rows, next_cursor = fetch_findings_batch(client, limit=FINDINGS_LIMIT, after=after)
    if rows:
        run.inserted_count = add_findings(db, org.id, parse_report(json.dumps(rows)))
    run.received_count = len(rows)
    if checkpoint is None:
        checkpoint = LocalFindingCheckpoint(organization_id=org.id, source_key=source_key)
        db.add(checkpoint)
    checkpoint.source_key = source_key
    checkpoint.after_host = next_cursor["host"] if next_cursor else None
    checkpoint.after_cve = next_cursor["cve"] if next_cursor else None
    run.status = "partial" if next_cursor else "completed"
    run.summary = "Continuation saved; next poll resumes the scan" if next_cursor else "Scan reached end; next poll starts a new scan"


def utc_stamp(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def update_agent_health(asset, row, now):
    observed = datetime.fromisoformat(row["timestamp"]) if "timestamp" in row else now
    if observed.tzinfo is None or observed > now + timedelta(seconds=30):
        raise ValueError("Invalid observation timestamp.")
    if asset.telemetry_observed_at and observed <= utc_stamp(asset.telemetry_observed_at):
        return False
    state = row["status"]
    if state not in {"active", "disconnected", "never_connected", "pending"}:
        state = "unknown"
    changed = (asset.telemetry_observed_at is None or asset.telemetry_status != state
               or observed - utc_stamp(asset.telemetry_observed_at) > timedelta(minutes=30))
    asset.telemetry_status = state
    asset.telemetry_observed_at = observed
    platform = row.get("os") or {}
    if platform.get("name"):
        asset.platform = str(platform["name"])[:64]
    if platform.get("version"):
        asset.os_version = str(platform["version"])[:120]
    if row.get("lastKeepAlive"):
        seen = datetime.fromisoformat(row["lastKeepAlive"])
        if seen.tzinfo and seen <= now and (
            not asset.last_seen_at or seen > utc_stamp(asset.last_seen_at)
        ):
            asset.last_seen_at = seen
    return changed


def observe_agent(db, asset, row, now):
    old_stamp = asset.telemetry_observed_at
    changed = update_agent_health(asset, row, now)
    if asset.telemetry_observed_at == old_stamp:
        return
    if not changed and db.scalar(select(AssetHealthObservation.observed_at).where(
        AssetHealthObservation.asset_id == asset.id
    ).limit(1)) is not None:
        return
    db.add(AssetHealthObservation(asset_id=asset.id, observed_at=asset.telemetry_observed_at, status=asset.telemetry_status))
    db.flush()
    # Preserve the most recent 100 actual reported transitions per asset.
    keep = select(AssetHealthObservation.observed_at).where(AssetHealthObservation.asset_id == asset.id).order_by(AssetHealthObservation.observed_at.desc()).limit(HISTORY_LIMIT)
    db.execute(delete(AssetHealthObservation).where(AssetHealthObservation.asset_id == asset.id, AssetHealthObservation.observed_at.not_in(keep)))


def synchronize(kind: str) -> None:
    now = datetime.now(UTC)
    run = IntegrationSyncRun(integration=kind, started_at=now, status="failed")
    try:
        with httpx.Client(verify=local_tls(), timeout=20, trust_env=False) as client:
            with SessionLocal.begin() as db:
                org = db.scalars(
                    select(Organization).where(Organization.data_origin == "operator")
                ).one()
                if kind == "findings":
                    sync_findings(db, client, org, run)
                elif kind == "agents":
                    # Serialize complete inventory scans across worker processes.
                    # Never write a prefix from a truncated or failed inventory.
                    if not db.scalar(text("SELECT pg_try_advisory_xact_lock(18882145)")):
                        run.status, run.summary = "skipped", "Another agent inventory poll is running"
                        run.finished_at = datetime.now(UTC)
                        db.add(run)
                        return
                    rows, truncated = fetch(client, kind, limit=AGENT_LIMIT)
                    if not isinstance(rows, list) or len(rows) > AGENT_LIMIT or truncated:
                        raise AgentInventoryError("Agent inventory scan limit exceeded; inventory retained")
                    for row in rows:
                        if row["id"] == "000":
                            continue
                        name = row["name"].lower()
                        if not HOST.fullmatch(name):
                            raise ValueError("Invalid agent name")
                        asset = bind_agent(db, org.id, name, row["id"])
                        observe_agent(db, asset, row, datetime.now(UTC))
                    run.status = "completed"
                    run.summary = "Complete enumeration of visible agent records"
                    if os.getenv("LOCAL_MONITORING") == "true" and not rows:
                        run.status = "skipped"
                        run.summary = "No recent agent snapshots"
                    run.received_count = len(rows)
                else:
                    raise ValueError("Unknown Wazuh source.")
                run.finished_at = datetime.now(UTC)
                db.add(run)
    except Exception as error:
        logger.warning(
            "Local Wazuh %s sync failed. Check TLS, permissions and response format.", kind
        )
        # Rollback the data and checkpoint; write a separate sanitized failure.
        with SessionLocal.begin() as db:
            db.add(IntegrationSyncRun(integration=kind, started_at=now,
                   finished_at=datetime.now(UTC), status="failed",
                   summary=str(error) if isinstance(error, AgentInventoryError) else None))


def check_connection() -> bool:
    """Read-only, bounded probes from the worker. Never log URLs or credentials."""
    from app.integrations.wazuh.client import HttpxWazuhClient

    settings = get_settings()
    if settings.app_env != "local" or os.getenv("AEGIS_LOCAL_LIVE") != "1":
        print("Wazuh connection check requires a local Live worker.")
        return False
    if not settings.wazuh_enabled:
        print("Wazuh is disabled. Configure Live monitoring and restart first.")
        return False

    def alerts():
        client = HttpxWazuhClient(settings)
        try:
            client.search(since=datetime.now(UTC) - timedelta(minutes=15), limit=1)
        finally:
            client.close()

    def probe(kind):
        with httpx.Client(verify=local_tls(), timeout=20, trust_env=False) as client:
            rows, _ = fetch(client, kind, limit=1)
            if not isinstance(rows, list) or len(rows) > 1:
                raise ValueError("Unexpected response")
            if kind == "agents" and os.getenv("LOCAL_MONITORING") == "true" and not rows:
                raise ValueError("No recent agent snapshots.")

    checks = [("Alert index", alerts)]
    if os.getenv("LOCAL_MONITORING") == "true":
        checks.append(("Recent agent monitoring snapshots", lambda: probe("agents")))
    elif os.getenv("LOCAL_MANAGER"):
        checks.append(("Manager agents", lambda: probe("agents")))
    if os.getenv("LOCAL_FINDINGS") == "true":
        checks.append(("Vulnerability index", lambda: probe("findings")))

    passed = True
    for label, check in checks:
        try:
            check()
        except Exception:
            print(f"FAIL {label}: check TLS, reachability, permissions and response format.")
            passed = False
        else:
            print(f"PASS {label}")
    return passed


if __name__ == "__main__":
    raise SystemExit(0 if check_connection() else 1)

