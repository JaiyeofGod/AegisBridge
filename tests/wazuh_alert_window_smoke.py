"""Real disposable Postgres smoke; HTTP is synthetic, never a live indexer."""
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
import json
import os
import httpx
from sqlalchemy import select, func
from app.core.config import Settings
from app.core.db import SessionLocal
from app.integrations.wazuh.client import HttpxWazuhClient
from app.models.integration import LocalAlertCheckpoint
from app.models.soc import AlertReference
from app.services import wazuh_sync as sync

now = datetime.now(UTC).replace(microsecond=0)
stamp = now - timedelta(minutes=1)
ms = int(stamp.timestamp() * 1000)
rows = [{"sort": [ms, f"backlog-{i:04d}"], "_source": {
    "id": f"backlog-{i:04d}", "timestamp": stamp.isoformat(), "rule": {"description": "Disposable alert"},
    "agent": {"id": "000", "name": "ci-manager"}}} for i in range(1251)]
requests = []
error = None


def transport(request):
    body = json.loads(request.content)
    requests.append(body)
    if error == "denied":
        return httpx.Response(403)
    if error == "shards":
        return httpx.Response(200, json={"_shards": {"failed": 1}, "hits": {"hits": []}})
    window = body["query"]["range"]["timestamp"]
    lower, upper = [int(datetime.fromisoformat(window[k]).timestamp() * 1000) for k in ("gte", "lte")]
    selected = [row for row in rows if lower <= row["sort"][0] <= upper and row["sort"] > body.get("search_after", [-1, ""])]
    return httpx.Response(200, json={"_shards": {"failed": 0}, "timed_out": False,
                                     "hits": {"total": len(selected), "hits": selected[:body["size"]]}})


settings = Settings(APP_ENV="local", AEGIS_LOCAL_LIVE=True, WAZUH_ENABLED=True,
                    WAZUH_INDEXER_URL="https://indexer.test", WAZUH_USERNAME="ci-reader",
                    WAZUH_PASSWORD="disposable-only", WAZUH_ALERT_LIMIT=500)


def poll(moment=now):
    # Synthetic HTTP cannot use real local CA or DNS; bypass only construction guards.
    with patch.dict(os.environ, {"AEGIS_LOCAL_LIVE": "0"}):
        client = HttpxWazuhClient(settings, transport=httpx.MockTransport(transport))
    try:
        return sync._run_local_window(SessionLocal, client, settings, moment)
    finally:
        client.close()


def state():
    with SessionLocal() as db:
        cp = db.scalars(select(LocalAlertCheckpoint)).one()
        count = db.scalar(select(func.count()).select_from(AlertReference).where(AlertReference.wazuh_alert_id.like("backlog-%")))
        return (cp.window_start, cp.window_end, cp.after_ms, cp.after_id), count


assert poll()["status"] == "partial"
first, count = state()
assert count == 500 and first[-1] == "backlog-0499"
# Simulate a separate worker process using a fresh session/client and a long outage.
future = now + timedelta(hours=2)
error = "denied"
assert poll(future)["status"] == "failed" and state() == (first, count)
error = "shards"
assert poll(future)["status"] == "failed" and state() == (first, count)
error = None
persist = sync._persist_rows

def fail_after_write(*args, **kwargs):
    persist(*args, **kwargs)
    args[0].flush()
    raise RuntimeError("disposable interrupted transaction")

with patch.object(sync, "_persist_rows", fail_after_write):
    assert poll(future)["status"] == "failed" and state() == (first, count)
assert poll(future)["status"] == "partial"
assert state()[1] == 1000
assert poll(future)["status"] == "completed"
assert state()[1] == 1251
assert state()[0][0] is None
# Change analyst state, then scan overlap and recover an event from the outage.
with SessionLocal.begin() as db:
    a = db.scalar(select(AlertReference).where(AlertReference.wazuh_alert_id == "backlog-0000"))
    a.status = "requires review"
    a.severity = "medium"
late = now + timedelta(minutes=45)
rows.append({"sort": [int(late.timestamp() * 1000), "backlog-late"], "_source": {
    "id": "backlog-late", "timestamp": late.isoformat(), "agent": {"id": "000"}}})
for _ in range(4):
    result = poll(future)
    if result["status"] == "completed":
        break
assert state()[1] == 1252
with SessionLocal() as db:
    a = db.scalar(select(AlertReference).where(AlertReference.wazuh_alert_id == "backlog-0000"))
    assert a.status == "requires review" and a.severity == "medium"
print("PASS durable 1251-alert backlog, source denial and shard failure, atomic rollback, outage catch-up and analyst state")
