"""Read-only synchronization for a single user's local Wazuh deployment."""

import json
import logging
import os
import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.models.integration import IntegrationSyncRun
from app.models.organization import Organization
from app.services.local_inventory import add_findings, device
from app.services.local_reports import HOST, parse_report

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


def fetch(client: httpx.Client, kind: str, *, limit: int = 1000) -> tuple[list, bool]:
    settings = get_settings()
    if kind == "agents":
        base = endpoint(os.environ["LOCAL_MANAGER"])
        login = client.post(
            base + "/security/user/authenticate",
            auth=(os.environ["LOCAL_MANAGER_USER"], os.environ["LOCAL_MANAGER_PASSWORD"]),
        )
        token = login.raise_for_status().json()["data"]["token"]
        response = client.get(
            base + "/agents",
            params={"limit": limit, "select": "id,name,status,lastKeepAlive,os.name,os.version"},
            headers={"Authorization": f"Bearer {token}"},
        )
        data = response.raise_for_status().json()["data"]
        items = data["affected_items"]
        return items, data["total_affected_items"] > len(items)
    base = endpoint(settings.wazuh_indexer_url or "")
    response = client.post(
        base + "/wazuh-states-vulnerabilities*/_search",
        auth=(settings.wazuh_username or "", settings.wazuh_password or ""),
        json={
            "size": limit,
            "track_total_hits": True,
            "_source": ["agent.name", "vulnerability.id"],
            "query": {"prefix": {"vulnerability.id": "CVE-"}},
        },
    )
    data = response.raise_for_status().json()["hits"]
    hits = data["hits"]
    total = data["total"]
    if isinstance(total, dict):
        total = total["value"]
    return hits, total > len(hits)


def synchronize(kind: str) -> None:
    now = datetime.now(UTC)
    run = IntegrationSyncRun(integration=kind, started_at=now, status="failed")
    try:
        with httpx.Client(verify=local_tls(), timeout=20, trust_env=False) as client:
            rows, truncated = fetch(client, kind)
        if not isinstance(rows, list) or len(rows) > 1000:
            raise ValueError("Unexpected response")
        with SessionLocal.begin() as db:
            org = db.scalars(
                select(Organization).where(Organization.data_origin == "operator")
            ).one()
            if kind == "agents":
                for row in rows:
                    if row["id"] == "000":
                        continue
                    name = row["name"].lower()
                    if not HOST.fullmatch(name):
                        raise ValueError("Invalid agent name")
                    asset = device(db, org.id, name)
                    state = row["status"]
                    if state not in {"active", "disconnected", "never_connected", "pending"}:
                        state = "unknown"
                    asset.telemetry_status = state
                    platform = row.get("os") or {}
                    asset.platform = str(platform.get("name") or "")[:64] or None
                    asset.os_version = str(platform.get("version") or "")[:120] or None
                    if row.get("lastKeepAlive"):
                        seen = datetime.fromisoformat(row["lastKeepAlive"])
                        if seen.tzinfo and (not asset.last_seen_at or seen > asset.last_seen_at):
                            asset.last_seen_at = seen
            elif rows:
                run.inserted_count = add_findings(db, org.id, parse_report(json.dumps(rows)))
        run.status = "partial" if truncated else "completed"
        run.received_count = len(rows)
    except Exception:
        logger.warning(
            "Local Wazuh %s sync failed. Check TLS, permissions and response format.", kind
        )
    run.finished_at = datetime.now(UTC)
    with SessionLocal.begin() as db:
        db.add(run)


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

    checks = [("Alert index", alerts)]
    if os.getenv("LOCAL_MANAGER"):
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
