"""Standalone smoke test. Run with PYTHONPATH=apps/api in the API dev environment.
Uses a disposable SQLite schema and mocked Wazuh HTTP responses. No live credentials.
"""

import io
import json
import os
import secrets
import sys
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import app.api.v1.auth
import app.api.v1.local
import app.local_account
import app.services.wazuh_sync
import httpx
from app.api.errors import register_exception_handlers
from app.core.config import Settings
from app.core.db import SessionLocal
from app.models import Asset, AssetVulnerability, Base
from app.models.integration import IntegrationSyncRun
from app.services import local_wazuh
from app.services.assets import effective_health, health_status_expression
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.pool import StaticPool

engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)


@event.listens_for(engine, "connect")
def conn(c, _):
    c.create_function("gen_random_uuid", 0, lambda: uuid4().hex)
    c.create_function("now", 0, lambda: datetime.now().isoformat())
    c.create_function("pg_advisory_xact_lock", 1, lambda v: 1)


names = [
    "users",
    "user_credentials",
    "organizations",
    "departments",
    "roles",
    "permissions",
    "access_entitlements",
    "user_roles",
    "integrations",
    "sessions",
    "audit_events",
    "asset_types",
    "assets",
    "vulnerabilities",
    "cve_records",
    "asset_vulnerabilities",
    "integration_sync_runs",
    "sync_states",
]
Base.metadata.create_all(engine, tables=[Base.metadata.tables[n] for n in names])
SessionLocal.configure(bind=engine)
os.environ["AEGIS_LOCAL_LIVE"] = "1"


def call(action, data):
    sys.argv = ["test", action]
    sys.stdin = io.StringIO(json.dumps(data))
    app.local_account.main()


payload = {
    "name": "Sample User",
    "email": "test@example.org",
    "password": secrets.token_hex(16),
    "organization": "My lab",
    "new_key": secrets.token_hex(32),
}
call("setup", payload)
try:
    call("setup", payload)
except app.local_account.BootstrapError:
    pass
else:
    raise AssertionError
api = FastAPI()
api.include_router(app.api.v1.auth.router, prefix="/api/v1")
api.include_router(app.api.v1.local.router)
register_exception_handlers(api)
client = TestClient(api)


def login():
    return client.post(
        "/api/v1/auth/login", json={k: payload[k] for k in ("email", "password")}
    )


url = "/api/v1/local/findings"
report = {
    "content": "hostname,cve\nmac,CVE-2026-1234\nmac,CVE-2026-1234\npc,CVE-2026-1234"
}
assert client.post(url, json=report).status_code == 401
r = login()
assert r.status_code == 200, r.text
assert client.post(url, json=report).status_code == 403
h = {"X-CSRF-Token": r.json()["csrf_token"]}
for n in [2, 0]:
    r = client.post(url, json=report, headers=h)
    assert r.json() == {"added": n, "unique": 2}, r.text
assert client.post(url, json={"content": "invalid"}, headers=h).status_code == 422
assert client.get("/api/v1/local/status").status_code == 200
reset = dict(
    payload,
    key=payload["new_key"],
    new_key=secrets.token_hex(32),
    password=secrets.token_hex(16),
)
call("reset", reset)
assert client.get("/api/v1/local/status").status_code == 401
assert login().status_code == 401
try:
    call("reset", reset)
except app.local_account.BootstrapError:
    pass
else:
    raise AssertionError
payload = reset
assert login().status_code == 200
print(
    "Setup, duplicate prevention, login, CSRF, report import, deduplication, validation, rotation, replay and revocation passed."
)
os.environ.update(
    LOCAL_MANAGER="https://manager.test",
    LOCAL_MANAGER_USER="reader",
    LOCAL_MANAGER_PASSWORD=secrets.token_hex(12),
)
settings = Settings(
    WAZUH_ENABLED=True,
    WAZUH_INDEXER_URL="https://indexer.test",
    WAZUH_USERNAME="reader",
    WAZUH_PASSWORD=secrets.token_hex(12),
)


def mock(request):
    if request.url.path == "/security/user/authenticate":
        return httpx.Response(200, json={"data": {"token": "mock"}})
    if request.url.path == "/agents":
        assert request.headers["authorization"] == "Bearer mock"
        return httpx.Response(
            200,
            json={
                "data": {
                    "affected_items": [
                        {
                            "name": "Device",
                            "id": "001",
                            "status": "active",
                            "lastKeepAlive": "2026-12-15T21:45:00+00:00",
                            "os": {"name": "macOS"},
                        }
                    ],
                    "total_affected_items": 1,
                }
            },
        )
    if "wazuh-monitoring-" in request.url.path:
        body = json.loads(request.content)
        assert body["aggs"]["agents"]["composite"]["size"] >= 2
        return httpx.Response(200, json={"aggregations": {"agents": {"buckets": [
            {"key": {"id": "001"}, "latest": {"hits": {"hits": [{"_source": {
                "id": "001", "name": "device", "status": "disconnected",
                "os": {"name": "macOS"}, "timestamp": datetime.now(UTC).isoformat()
            }}]}}}
        ]}}})
    if "wazuh-alerts" in request.url.path:
        assert json.loads(request.content)["size"] == 1
        return httpx.Response(200, json={"hits": {"total": 0, "hits": []}})
    assert "wazuh-states-vulnerabilities" in request.url.path
    body = json.loads(request.content)
    composite = body["aggs"]["findings"]["composite"]
    assert composite["size"] <= 250
    buckets = [] if "after" in composite else [
        {"key": {"host": "device", "cve": "CVE-2026-2222"}, "doc_count": 99}
    ]
    return httpx.Response(200, json={"aggregations": {"findings": {"buckets": buckets}}})



real_client = httpx.Client


def fake_client(**kwargs):
    return real_client(transport=httpx.MockTransport(mock))


with (
    patch.object(local_wazuh, "get_settings", return_value=settings),
    patch.object(httpx, "Client", fake_client),
):
    with patch.dict(os.environ, {"LOCAL_FINDINGS": "true"}):
        assert local_wazuh.check_connection()
        with patch.object(local_wazuh, "fetch", side_effect=RuntimeError("private diagnostic")):
            output = io.StringIO()
            with patch.object(sys, "stdout", output):
                assert not local_wazuh.check_connection()
            assert "private diagnostic" not in output.getvalue()
    for source in ["agents", "findings", "findings"]:
        local_wazuh.synchronize(source)
with SessionLocal() as db:
    assert [r.status for r in db.scalars(select(IntegrationSyncRun))] == [
        "completed"
    ] * 3
    d = db.scalars(select(Asset).where(Asset.hostname == "device")).one()
    assert d.telemetry_status == "active" and d.platform == "macOS"
    assert len(db.scalars(select(AssetVulnerability)).all()) == 3
with (
    patch.object(local_wazuh, "get_settings", return_value=settings),
    patch.object(httpx, "Client", fake_client),
    patch.dict(os.environ, {"LOCAL_MONITORING": "true", "LOCAL_FINDINGS": "true"}),
):
    assert local_wazuh.check_connection()
    def two_snapshots(request):
        response = mock(request)
        payload = response.json()
        buckets = payload["aggregations"]["agents"]["buckets"]
        duplicate = json.loads(json.dumps(buckets[0]))
        duplicate["key"]["id"] = "002"
        duplicate["latest"]["hits"]["hits"][0]["_source"]["id"] = "002"
        buckets.append(duplicate)
        return httpx.Response(200, json=payload)

    with real_client(transport=httpx.MockTransport(two_snapshots)) as source:
        rows, partial = local_wazuh.fetch_monitoring(source, limit=1)
        assert len(rows) == 1 and partial

    def stale_snapshot(request):
        payload = mock(request).json()
        row = payload["aggregations"]["agents"]["buckets"][0]["latest"]["hits"]["hits"][0]["_source"]
        row["timestamp"] = "2000-01-01T00:00:00+00:00"
        return httpx.Response(200, json=payload)

    with real_client(transport=httpx.MockTransport(stale_snapshot)) as source:
        try:
            local_wazuh.fetch_monitoring(source, limit=1)
        except ValueError:
            pass
        else:
            raise AssertionError("Stale monitoring snapshot accepted")
    local_wazuh.synchronize("agents")
    with SessionLocal() as db:
        assert db.scalars(select(Asset).where(Asset.hostname == "device")).one().telemetry_status == "disconnected"
    with patch.object(local_wazuh, "fetch", return_value=([], False)):
        local_wazuh.synchronize("agents")
        assert not local_wazuh.check_connection()
    with SessionLocal() as db:
        assert db.scalars(select(Asset).where(Asset.hostname == "device")).one().telemetry_status == "disconnected"
        assert db.scalars(select(IntegrationSyncRun).where(IntegrationSyncRun.status == "skipped")).one().summary == "No recent agent snapshots"
print("Manager auth, agent status, monitoring snapshots, empty-source handling, indexer CVEs and reimport passed.")

# Verify stale status and filtering agree, and older snapshots cannot undo newer status.
with SessionLocal.begin() as db:
    d = db.scalars(select(Asset).where(Asset.hostname == "device")).one()
    now = datetime.now(UTC)
    d.telemetry_status = "active"
    d.telemetry_observed_at = now - timedelta(minutes=31)
    assert effective_health(d, now) == "stale"
    db.flush()  # SessionLocal disables autoflush; query the persisted observation.
    assert db.scalar(select(health_status_expression(now)).where(Asset.id == d.id)) == "stale"
    local_wazuh.update_agent_health(d, {"status": "active", "timestamp": now.isoformat()}, now)
    local_wazuh.update_agent_health(d, {"status": "disconnected", "timestamp": (now - timedelta(minutes=1)).isoformat()}, now)
    assert effective_health(d, now) == "active"
    assert d.platform == "macOS"
    db.flush()
    assert db.scalar(select(health_status_expression(now)).where(Asset.id == d.id)) == "active"

# Distinct results across composite pages, and incomplete query is not committed.
def paged(request):
    body = json.loads(request.content)["aggs"]["findings"]["composite"]
    i = int(body["after"]["cve"].split("-")[-1]) if "after" in body else 1000
    keys = [{"host": "device", "cve": f"CVE-2026-{n}"} for n in range(i+1, min(i+1+body["size"], 1302))]
    result = {"buckets": [{"key": k, "doc_count": 25} for k in keys]}
    if keys:
        result["after_key"] = keys[-1]
    return httpx.Response(200, json={"aggregations": {"findings": result}})

with patch.object(local_wazuh, "get_settings", return_value=settings):
    with real_client(transport=httpx.MockTransport(paged)) as source:
        rows, partial = local_wazuh.fetch_findings(source, limit=300)
        assert len(rows) == 300 and partial
        assert len({row["_source"]["vulnerability"]["id"] for row in rows}) == 300
    with real_client(transport=httpx.MockTransport(paged)) as source:
        rows, partial = local_wazuh.fetch_findings(source, limit=1000)
        assert len(rows) == 301 and not partial
    with real_client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"timed_out": True}))) as source:
        try:
            local_wazuh.fetch_findings(source, limit=1)
        except ValueError:
            pass
        else:
            raise AssertionError("Incomplete query accepted")
print("PASS device health freshness, out-of-order protection and paginated unique CVEs")
