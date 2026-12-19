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
from app.models.assets import AssetHealthObservation
from app.models.integration import LocalFindingCheckpoint
from app.models.integration import IntegrationSyncRun
from app.services import local_wazuh
from app.services.assets import effective_health, health_status_expression
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.pool import StaticPool

engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)


@event.listens_for(engine, "connect")
def conn(c, _):
    c.create_function("gen_random_uuid", 0, lambda: uuid4().hex)
    c.create_function("now", 0, lambda: datetime.now().isoformat())
    c.create_function("pg_advisory_xact_lock", 1, lambda v: 1)
    c.create_function("pg_try_advisory_xact_lock", 1, lambda v: 1)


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
    "local_finding_checkpoints",
    "asset_health_observations",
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
assert client.get("/api/v1/local/monitoring").status_code == 401
assert client.get("/api/v1/local/assets/unknown/health").status_code == 401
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
                "os": {"name": "macOS"}, "timestamp": body["query"]["bool"]["filter"][0]["range"]["timestamp"]["lte"]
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

# Check real 1,000-pair request boundary without creating 1,000 DB records.
def large_page(request):
    body = json.loads(request.content)["aggs"]["findings"]["composite"]
    i = int(body["after"]["cve"].split("-")[-1]) if "after" in body else 1000
    keys = [{"host": "large", "cve": f"CVE-2026-{n}"} for n in range(i+1, min(i+1+body["size"], 2252))]
    result = {"buckets": [{"key": k, "doc_count": 2} for k in keys]}
    if keys:
        result["after_key"] = keys[-1]
    return httpx.Response(200, json={"aggregations": {"findings": result}})

with patch.object(local_wazuh, "get_settings", return_value=settings):
    with real_client(transport=httpx.MockTransport(large_page)) as source:
        first, cursor = local_wazuh.fetch_findings_batch(source, limit=1000)
        assert len(first) == 1000 and cursor == {"host": "large", "cve": "CVE-2026-2000"}
        second, cursor = local_wazuh.fetch_findings_batch(source, limit=1000, after=cursor)
        assert len(second) == 251 and cursor is None
        assert len({r["_source"]["vulnerability"]["id"] for r in first + second}) == 1251

# Lower the per-poll budget to exercise persistence, rollbacks and wraparound.
def small_page(request):
    body = json.loads(request.content)["aggs"]["findings"]["composite"]
    i = int(body["after"]["cve"].split("-")[-1]) if "after" in body else 3000
    keys = [{"host": "resume", "cve": f"CVE-2026-{n}"} for n in range(i+1, min(i+1+body["size"], 3014))]
    result = {"buckets": [{"key": k, "doc_count": 1} for k in keys]}
    if keys:
        result["after_key"] = keys[-1]
    return httpx.Response(200, json={"aggregations": {"findings": result}})

def fake_pages(**kwargs):
    return real_client(transport=httpx.MockTransport(small_page))

def checkpoint_state():
    with SessionLocal() as db:
        checkpoint = db.scalars(select(LocalFindingCheckpoint)).one()
        return checkpoint.after_host, checkpoint.after_cve, db.scalar(select(func.count()).select_from(AssetVulnerability))

with (
    patch.object(local_wazuh, "get_settings", return_value=settings),
    patch.object(httpx, "Client", fake_pages),
    patch.object(local_wazuh, "FINDINGS_LIMIT", 5),
):
    local_wazuh.synchronize("findings")
    assert checkpoint_state() == ("resume", "CVE-2026-3005", 8)
    original_add = local_wazuh.add_findings
    def fail_after_write(db, org, rows):
        original_add(db, org, rows)
        db.flush()
        raise RuntimeError("private simulated failure")
    with patch.object(local_wazuh, "add_findings", side_effect=fail_after_write):
        local_wazuh.synchronize("findings")
    assert checkpoint_state() == ("resume", "CVE-2026-3005", 8)
    local_wazuh.synchronize("findings")
    assert checkpoint_state() == ("resume", "CVE-2026-3010", 13)
    local_wazuh.synchronize("findings")
    assert checkpoint_state() == (None, None, 16)
    local_wazuh.synchronize("findings")
    assert checkpoint_state() == ("resume", "CVE-2026-3005", 16)

# Changing the configured source resets the continuation, never skips the new source.
with (
    patch.object(local_wazuh, "get_settings", return_value=settings.model_copy(update={"wazuh_indexer_url": "https://other-indexer.test"})),
    patch.object(httpx, "Client", fake_pages),
    patch.object(local_wazuh, "FINDINGS_LIMIT", 5),
):
    local_wazuh.synchronize("findings")
    assert checkpoint_state() == ("resume", "CVE-2026-3005", 16)

# History only records real changes/new observations after a gap, is bounded,
# and never accepts an older observation as a new transition.
with SessionLocal.begin() as db:
    d = db.scalars(select(Asset).where(Asset.hostname == "device")).one()
    asset_id = d.human_id
    now = datetime.now(UTC)
    d.telemetry_observed_at = now - timedelta(minutes=200)
    for i in range(105):
        sample = now - timedelta(minutes=106-i)
        local_wazuh.observe_agent(db, d, {"timestamp": sample.isoformat(), "status": "active" if i % 2 else "disconnected"}, now)
    local_wazuh.observe_agent(db, d, {"timestamp": (now - timedelta(minutes=3)).isoformat(), "status": "active"}, now)
    local_wazuh.observe_agent(db, d, {"timestamp": (now - timedelta(minutes=1)).isoformat(), "status": "disconnected"}, now)
    assert db.scalar(select(func.count()).select_from(AssetHealthObservation).where(AssetHealthObservation.asset_id == d.id)) == 100
    before = db.scalar(select(func.count()).select_from(AssetHealthObservation))
    local_wazuh.observe_agent(db, d, {"timestamp": now.isoformat(), "status": "disconnected"}, now)
    assert db.scalar(select(func.count()).select_from(AssetHealthObservation)) == before

r = client.get(f"/api/v1/local/assets/{asset_id}/health")
assert r.status_code == 200 and len(r.json()) == 100 and r.json()[0]["status"] == "disconnected", r.text
assert client.get("/api/v1/local/assets/not-a-real-asset/health").status_code == 404
with patch.object(app.api.v1.local, "get_settings", return_value=settings), patch.dict(os.environ, {"LOCAL_FINDINGS": "true"}):
    polls = client.get("/api/v1/local/monitoring")
    assert polls.status_code == 200, polls.text
    finding = next(x for x in polls.json() if x["source"] == "findings")
    assert finding["state"] == "partial" and finding["last_completed_at"]
    assert "cursor" not in polls.text and "resume" not in polls.text
    with SessionLocal.begin() as db:
        db.add(IntegrationSyncRun(integration="agents", started_at=datetime.now(UTC)-timedelta(minutes=20), finished_at=datetime.now(UTC)-timedelta(minutes=20), status="failed"))
        # Make the existing agent poll older so the latest failure is overdue.
        for run in db.scalars(select(IntegrationSyncRun).where(IntegrationSyncRun.integration == "agents")):
            run.started_at -= timedelta(hours=1)
    agent = next(x for x in client.get("/api/v1/local/monitoring").json() if x["source"] == "agents")
    assert agent["state"] == "overdue" and agent["latest_result"] == "failed"
print("PASS resumable findings >1000, atomic rollback, source reset, bounded health history and monitoring status")


# Complete 1,251-agent inventory, stable time window, repeat scan and persisted
# identity conflicts. This uses only in-memory SQLite and synthetic HTTP pages.
seen_windows = set()
fixture_agents = [
    {"id": f"{i:04}", "name": f"inventory-{i}", "status": "active" if i != 3250 else "unrecognized"}
    for i in range(2000, 3251)
]


def inventory_response(request, items):
    assert "wazuh-monitoring-" in request.url.path
    body = json.loads(request.content)
    composite = body["aggs"]["agents"]["composite"]
    interval = body["query"]["bool"]["filter"][0]["range"]["timestamp"]
    seen_windows.add((interval["gte"], interval["lte"]))
    after = composite.get("after", {}).get("id", "")
    rows = [item for item in items if item["id"] > after][:composite["size"]]
    buckets = [
        {"key": {"id": item["id"]}, "latest": {"hits": {"hits": [
            {"_source": {**item, "timestamp": interval["lte"]}}
        ]}}}
        for item in rows
    ]
    agents = {"buckets": buckets}
    if rows:
        agents["after_key"] = {"id": rows[-1]["id"]}
    return httpx.Response(200, json={"aggregations": {"agents": agents}})


def scan_transport(handler):
    return lambda **kwargs: real_client(transport=httpx.MockTransport(handler))


def latest_agent_run(db):
    return db.scalars(select(IntegrationSyncRun).where(
        IntegrationSyncRun.integration == "agents"
    ).order_by(IntegrationSyncRun.started_at.desc())).first()


def inventory_state():
    with SessionLocal() as db:
        assets = db.scalars(select(Asset).where(Asset.hostname.like("inventory-%"))).all()
        return {a.hostname: (a.human_id, a.wazuh_agent_id, a.telemetry_status) for a in assets}


with (
    patch.object(local_wazuh, "get_settings", return_value=settings),
    patch.dict(os.environ, {"LOCAL_MONITORING": "true"}),
):
    with patch.object(httpx, "Client", scan_transport(lambda request: inventory_response(request, fixture_agents))):
        local_wazuh.synchronize("agents")
        assert len(seen_windows) == 1
        before = inventory_state()
        assert len(before) == 1251 and before["inventory-3250"][2] == "unknown"
        assert before["inventory-2000"][1:] == ("2000", "active")
        with SessionLocal() as db:
            assert latest_agent_run(db).status == "completed"
            assert latest_agent_run(db).received_count == 1251
        local_wazuh.synchronize("agents")
        assert inventory_state() == before
        # A cap is an explicit failed scan, not a committed prefix.
        with patch.object(local_wazuh, "AGENT_LIMIT", 250):
            local_wazuh.synchronize("agents")
            with SessionLocal() as db:
                assert latest_agent_run(db).status == "failed"

    conflicting_scans = [
        [{"id": "1999", "name": "inventory-fresh", "status": "active"},
         {"id": "2000", "name": "inventory-renamed", "status": "disconnected"}],
        [{"id": "1999", "name": "inventory-fresh", "status": "active"},
         {"id": "4000", "name": "inventory-2000", "status": "disconnected"}],
        [{"id": "1999", "name": "inventory-fresh", "status": "active"},
         {"id": "4000", "name": "INVENTORY-FRESH", "status": "disconnected"}],
    ]
    for items in conflicting_scans:
        with patch.object(httpx, "Client", scan_transport(lambda request: inventory_response(request, items))):
            local_wazuh.synchronize("agents")
        assert inventory_state() == before, "Conflicting scan changed existing assets"
        with SessionLocal() as db:
            assert latest_agent_run(db).status == "failed"

    # Restricted indexer access is not an empty inventory or a status change.
    with patch.object(httpx, "Client", scan_transport(lambda request: httpx.Response(403))):
        local_wazuh.synchronize("agents")
    assert inventory_state() == before
    with SessionLocal() as db:
        assert latest_agent_run(db).status == "failed"
print("PASS complete 1251-agent inventory, deduplication, retained identity bindings, collision rollback and denied access")
