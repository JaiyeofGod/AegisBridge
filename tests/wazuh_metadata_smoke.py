"""Run only inside the disposable Live deployment created by deployment_smoke."""
from datetime import UTC, datetime

from sqlalchemy import select

from app.core.db import SessionLocal
from app.integrations.wazuh.alerts import normalize_hit
from app.models.soc import AlertReference
from app.services.alerts import get_alert, list_alerts
from app.services.support import PageParams
from app.services.wazuh_sync import _persist

now = datetime.now(UTC)
source_id = "ci-disposable-alert"
# Use a non-endpoint agent so this fixture does not alter inventory.
sparse = normalize_hit({"_id": source_id, "_source": {"id": source_id, "timestamp": now.isoformat()}})
rich = normalize_hit({
    "_id": source_id,
    "_source": {
        "id": source_id,
        "timestamp": now.isoformat(),
        "rule": {"id": "5503", "level": 7, "description": "CI disposable authentication event",
                 "mitre": {"id": ["T1110"], "tactic": ["Credential Access"]}},
        "agent": {"id": "000", "name": "ci-manager"},
        "data": {"srcip": "192.0.2.10", "dstuser": "ci-user"},
    },
})
assert sparse is not None and rich is not None
assert _persist(SessionLocal, (sparse,), now) == (1, 0)
with SessionLocal() as db:
    full = db.scalar(select(AlertReference).where(AlertReference.wazuh_alert_id == source_id))
    assert full is not None
    human_id = full.human_id
    full.severity = "medium"
    full.status = "requires review"
    full.data_origin = "simulated"
    db.commit()

assert _persist(SessionLocal, (rich,), now) == (0, 1)
with SessionLocal() as db:
    full = db.scalar(select(AlertReference).where(AlertReference.wazuh_alert_id == source_id))
    assert full.summary == sparse.description and full.source_rule_level is None
    full.data_origin = "wazuh"
    db.commit()

assert _persist(SessionLocal, (rich,), now) == (0, 1)
assert _persist(SessionLocal, (sparse,), now) == (0, 1)
with SessionLocal() as db:
    item = get_alert(db, human_id)
    assert item.summary == rich.description
    assert item.source_rule_id == "5503" and item.source_rule_level == 7
    assert item.source_attack_technique_ids == ["T1110"]
    assert item.source_src_ip == "192.0.2.10"
    assert item.severity == "medium" and item.status == "requires review"
    page = list_alerts(db, PageParams(), data_origin="wazuh", attack_technique="T1110")
    listed = next(row for row in page.items if row.id == human_id)
    assert listed.source_rule_level == 7 and listed.source_attack_technique_ids == ["T1110"]
print("PASS metadata recovery, origin collision, deduplication and analyst triage preservation")
