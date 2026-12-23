"""Disposable Postgres/API acceptance; no external lookups or real endpoints."""
import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select
from app.core.db import SessionLocal
from app.main import create_app
from app.models.soc import AlertReference
from app.models.vulnerability import CveRecord, Vulnerability, SsvcAssessment

now = datetime.now(UTC) - timedelta(seconds=1)
today = now.date().isoformat()
cves = [f"CVE-2026-98761{i}" for i in range(5)]
cve = cves[0]
prefix = "/api/v1/local"
with TestClient(create_app(), base_url="http://127.0.0.1:8788") as client:
    assert client.get(prefix + "/network/observations").status_code == 401
    login = client.post("/api/v1/auth/login", json={"email": SMOKE_EMAIL, "password": SMOKE_PASSWORD})
    assert login.status_code == 200, login.status_code
    headers = {"X-CSRF-Token": login.json()["csrf_token"]}
    def request(method, path, body=None, expected=200, local=True):
        result = client.request(method, (prefix if local else "/api/v1") + path, json=body, headers=headers)
        assert result.status_code == expected, (path, result.status_code, result.text[:300])
        return result.json()

    neighbor = {"source": "neighbors", "sensor": "ci-lab", "interface": "eth1",
                "subnet": "192.168.20.0/24", "authorized": True,
                "content": json.dumps([{"ip": "192.168.20.2", "state": "REACHABLE", "timestamp": now.isoformat()}])}
    assert client.post(prefix + "/network/import", json=neighbor).status_code == 403
    request("POST", "/network/import", dict(neighbor, authorized=False), 403)
    request("POST", "/network/import", dict(neighbor, subnet="8.8.8.0/24"), 422)
    assert request("POST", "/network/import", neighbor)["added"] == 1
    assert request("POST", "/network/import", neighbor)["added"] == 0
    eve = {"timestamp": now.isoformat(), "event_type": "alert", "src_ip": "192.168.20.2",
           "dest_ip": "192.168.21.3", "proto": "UDP", "alert": {"signature_id": 12345, "severity": 1},
           "payload": "sensitive-marker", "flow_id": 99}
    sensor = dict(neighbor, source="suricata", content=json.dumps(eve))
    assert request("POST", "/network/import", sensor)["added"] == 1
    assert request("POST", "/network/import", dict(neighbor, source="dhcp"))["added"] == 1
    dns = dict(eve, event_type="dns", dns={"rcode":"NXDOMAIN","rrname":"private-marker"})
    assert request("POST", "/network/import", dict(sensor, content=json.dumps(dns)))["added"] == 1
    summary = request("GET", "/network/summary")
    assert summary["observed_addresses"] == 1
    assert any(row["kind"] == "dns" and row["rule_or_dns_code"] == "NXDOMAIN" for row in summary["observations"])
    assert "private-marker" not in str(summary)
    stored = request("GET", "/network/observations")
    assert stored["counts"]["discovered"] == 1 and stored["counts"]["alert"] == 1
    assert "sensitive-marker" not in str(stored) and "192.168.21.3" not in str(stored)
    assert all(row["device_identity"] == "discovered_not_managed" for row in stored["items"])
    assert any("sensor-priority-1" in row["review_rules"] for row in stored["items"])
    assert client.post(prefix + "/detections/events/export", json={"source":"suricata","authorized":True}).status_code == 403
    request("POST", "/detections/events/export", {"source":"suricata","authorized":False}, 403)
    exported = request("POST", "/detections/events/export", {"source":"suricata","authorized":True})
    assert len(json.loads(exported["content"])) == 2 and exported["event_count"] == 2
    assert exported["sha256"] == hashlib.sha256(exported["content"].encode()).hexdigest()
    assert all(row["logsource"] == {"product":"suricata"} for row in json.loads(exported["content"]))
    assert "192.168" not in exported["content"] and "private-marker" not in exported["content"]
    assert any(row["data"]["rule_level"] == 1 for row in json.loads(exported["content"]) if row["data"]["kind"] == "alert")
    print("PASS bounded selected Sigma metadata export, authorization and digest")
    print("PASS scoped passive metadata, authorization, deduplication and redaction")

    report = "hostname,cve,title\n" + "\n".join(f"ci-review-lab,{cid},Synthetic review" for cid in cves)
    assert request("POST", "/findings", {"content": report})["added"] == 5
    with SessionLocal() as db:
        findings = db.scalars(select(Vulnerability).join(CveRecord).where(CveRecord.cve_id.in_(cves))).all()
        ids = {row.cve_record.cve_id: (row.human_id, row.asset_findings[0].asset.human_id) for row in findings}
        org = findings[0].organization_id
        assert len(ids) == 5
    for cid, decision in zip(cves, ("track", "track_star", "attend", "act", "pending_review"), strict=True):
        vid, aid = ids[cid]
        request("POST", f"/vulnerabilities/{vid}/ssvc", {"asset_id": aid, "decision": decision, "rationale": "Synthetic approval."})
    def snapshot(src, content, expected=200, digest=None):
        body = content if isinstance(content, str) else json.dumps(content)
        return request("POST", "/intelligence/import", {"source": src, "source_date": today, "content": body,
            "sha256": digest or hashlib.sha256(body.encode()).hexdigest()}, expected)
    nvd = {"timestamp": now.isoformat(), "totalResults": 1, "startIndex": 0, "vulnerabilities": [
        {"cve": {"id": cve, "published": now.isoformat(), "lastModified": now.isoformat(),
                 "metrics": {"cvssMetricV31": [{"type": "Primary", "cvssData": {"version": "3.1", "baseScore": 7.5}}]}}}]}
    kev = {"catalogVersion": "ci", "dateReleased": today, "count": 1, "vulnerabilities": [
        {"cveID": cve, "dateAdded": today, "vulnerabilityName": "Synthetic", "knownRansomwareCampaignUse": "Unknown"}]}
    epss = f"#model_version:v2025.03.14,score_date:{today}\ncve,epss,percentile\n{cve},0.123456,0.765432\n"
    assert snapshot("nvd", nvd, 422, "0"*64)
    snapshot("nvd", dict(nvd, totalResults=2), 422)
    for src, body in (("nvd", nvd), ("kev", kev), ("epss", epss), ("osv", {"id": "GHSA-ci-review", "aliases": [cve], "modified": now.isoformat()})):
        assert snapshot(src, body)["matched"] == 1
        assert snapshot(src, body)["matched"] == 1
    snapshot("epss", epss.replace("0.123456", "0.222222"), 422)
    snapshot("kev", dict(kev, count=2), 422)
    states = {row["source"]: row["state"] for row in request("GET", "/intelligence/snapshots")}
    assert all(states[s] == "current" for s in ("nvd", "kev", "epss", "osv"))
    assert states["attack"] == "missing"
    assert request("GET", "/intelligence/osv")["items"][0]["cve_id"] == cve
    request("POST", f"/vulnerabilities/{ids[cve][0]}/intelligence/refresh", expected=403, local=False)
    with SessionLocal.begin() as db:
        record = db.scalar(select(CveRecord).where(CveRecord.cve_id == cve))
        assert record.cvss_base_score == Decimal("7.5")
        assert len(record.epss_snapshots) == 1 and record.epss_snapshots[0].epss == Decimal("0.123456")
        assert record.kev_record is not None
        assert len(db.scalars(select(SsvcAssessment).where(SsvcAssessment.rationale == "Synthetic approval.")).all()) == 5
        db.add(AlertReference(organization_id=org, human_id="AL-CI-456", wazuh_alert_id="ci-phase456",
            severity="not_assigned", status="new", summary="Synthetic metadata review",
            telemetry_source="wazuh", data_origin="wazuh", observed_at=datetime.now(UTC),
            attack_technique_ids=["T1110.001"]))
    print("PASS verified offline intelligence, conflict rollback, five SSVC decisions and blocked external lookup")
    validated = request("POST", "/detections/validate")
    assert validated["rule_count"] == 12 and validated["passed_count"] == validated["case_count"] == 36
    catalog = request("GET", "/detections")
    assert catalog["validation"]["passed"] == 36 and catalog["deployed"] is False
    reviewed = request("GET", "/detections/review")
    assert any(r["alert_id"] == "AL-CI-456" and "auth-password" in r["review_rules"] for r in reviewed["items"])
    triage = request("POST", "/alerts/AL-CI-456/triage", {"status": "in_review", "severity": "medium", "rationale": "Authorized lab review."})
    assert triage["status"] == "in_review"
    print("PASS versioned 12-rule review pack, 36 synthetic fixtures and explicit alert triage")
