"""Actual pySigma engine smoke using disposable, synthetic normalized events."""
import hashlib
import json
from pathlib import Path
import tempfile

from deploy.local import sigma_review

RULE = """title: Synthetic Suricata DNS response review
id: 00000000-0000-4000-8000-000000000001
status: test
logsource:
    product: suricata
detection:
    selection:
        kind: dns
        rule_id: NXDOMAIN
    condition: selection
level: informational
"""
events = [{"timestamp": "2026-01-01T00:00:00Z", "logsource": {"product": source},
           "data": {"kind": kind, "rule_id": code}} for source, kind, code in (
               ("suricata", "dns", "NXDOMAIN"),
               ("suricata", "dns", "NOERROR"),
               ("wazuh", "dns", "NXDOMAIN"),
               ("suricata", "flow", "NXDOMAIN"))]

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    rules, records, output = root/"rules.yml", root/"events.json", root/"report.json"
    rules.write_text(RULE)
    records.write_text(json.dumps(events))
    digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    result = sigma_review.run(rules, digest(rules), records, digest(records), output)
    report = json.loads(output.read_bytes())
    assert result == digest(output)
    assert report["engine_version"] == "2.5.0"
    assert report["event_count"] == 4
    assert report["rules"] == [{"id":"00000000-0000-4000-8000-000000000001","matches":1}]
    print("PASS actual pySigma engine; positive, negative, source routing and digest-bound report")

    from deploy.local import sigma_watch
    calls = []
    content = records.read_text()
    def request(path, body):
        if path.endswith("/export"):
            return {"format":"sigma-events-v1", "source":"suricata", "content":content,
                    "sha256":digest(records), "truncated":False, "event_count":4}
        calls.append(body)
        return {"added":1, "rules":1, "sha256":body["sha256"]}
    checkpoint = root/"checkpoint.json"
    result = sigma_watch.poll(rules, digest(rules), "suricata", checkpoint, "test", request)
    assert result["rules"] == report["rules"]
    assert sigma_watch.poll(rules, digest(rules), "suricata", checkpoint, "test", request) is None
    assert len(calls) == 1
    def truncated(path, body):
        return dict(request(path, body), truncated=True)
    try:
        sigma_watch.poll(rules, digest(rules), "suricata", checkpoint, "test", truncated)
    except ValueError:
        pass
    else:
        raise AssertionError("Truncated export accepted")
    print("PASS scheduled Sigma report import, replay suppression and incomplete-window rejection")
