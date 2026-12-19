"""Versioned exact-match detection review rules over already-normalized metadata.

A deliberately small Sigma-shaped selection subset. No arbitrary Sigma execution,
vendor rule installation, raw log capture, active response or auto suppression.
"""
from datetime import UTC, datetime
import hashlib
import json
from uuid import UUID, uuid5


VERSION = "1.0.0"
NAMESPACE = UUID("e5e1384c-8cdf-4e64-9c5c-39ae111e779a")
# These categorize the sensor's reported technique, not an independent assertion
# that a technique occurred. Suricata severity is kept separate from analyst score.
WAZUH = (
    ("auth-password", "Password guessing reference", "T1110.001"),
    ("sudo-escalation", "Sudo privilege escalation reference", "T1548.003"),
    ("valid-account", "Valid account reference", "T1078"),
    ("sensor-impairment", "Impair defenses reference", "T1562.001"),
    ("powershell", "PowerShell reference", "T1059.001"),
    ("unix-shell", "Unix shell reference", "T1059.004"),
    ("file-transfer", "Ingress tool transfer reference", "T1105"),
    ("remote-desktop", "Remote desktop reference", "T1021.001"),
)
SURICATA = (
    ("sensor-priority-1", "Suricata priority one alert", {"kind": "alert", "rule_level": 1}),
    ("sensor-priority-2", "Suricata priority two alert", {"kind": "alert", "rule_level": 2}),
    ("sensor-priority-3", "Suricata priority three alert", {"kind": "alert", "rule_level": 3}),
    ("sensor-udp", "Suricata UDP alert", {"kind": "alert", "protocol": "UDP"}),
)


def _rule(key, title, source, selection, tags=()):
    return {
        "id": str(uuid5(NAMESPACE, key)),
        "key": key,
        "title": title,
        "version": VERSION,
        "status": "experimental",
        "logsource": {"product": source, "definition": "AegisBridge selected normalized metadata only"},
        "detection": {"selection": selection, "condition": "selection"},
        "tags": list(tags),
        "falsepositives": ["Authorized administrator or test activity; review source context."],
    }


RULES = tuple(_rule(key, title, "wazuh", {"attack_technique": tag}, ("attack." + tag.lower(),))
              for key, title, tag in WAZUH) + tuple(
    _rule(key, title, "suricata", selection) for key, title, selection in SURICATA
)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def matches(rule, event):
    if event.get("source") != rule["logsource"]["product"]:
        return False
    for key, exact in rule["detection"]["selection"].items():
        value = event.get(key)
        if key == "attack_technique":
            if not isinstance(value, (tuple, list)) or exact not in value:
                return False
        elif type(value) is not type(exact) or value != exact:
            return False
    return True


def classify(event):
    return [rule["key"] for rule in RULES if matches(rule, event)]


def fixtures():
    cases = []
    for rule in RULES:
        selection = rule["detection"]["selection"]
        event = {"source": rule["logsource"]["product"], **selection}
        if "attack_technique" in event:
            event["attack_technique"] = [event["attack_technique"]]
        cases.append((rule["key"], event, True))
        # A benign near miss differs in one required field; incorrect source never matches.
        negative = dict(event)
        field = next(iter(selection))
        negative.pop(field)
        cases.append((rule["key"], negative, False))
        cases.append((rule["key"], dict(event, source="unrelated"), False))
    return cases


def validation():
    rules = {rule["key"]: rule for rule in RULES}
    cases = fixtures()
    results = [matches(rules[key], event) == expected for key, event, expected in cases]
    return {"pack_sha256": digest(RULES), "fixture_sha256": digest(cases),
            "passed_count": sum(results), "case_count": len(results),
            "rule_count": len(rules), "kind": "synthetic_metadata_fixtures"}


def record_validation(session, organization_id):
    from sqlalchemy import select, text
    from app.models.local_security import LocalRuleValidation
    result = validation()
    if result["passed_count"] != result["case_count"]:
        raise ValueError("Rule validation failed.")
    session.execute(text("SELECT pg_advisory_xact_lock(18882150)"))
    row = session.scalar(select(LocalRuleValidation).where(
        LocalRuleValidation.organization_id == organization_id,
        LocalRuleValidation.pack_sha256 == result["pack_sha256"],
    ))
    values = {key: result[key] for key in ("pack_sha256", "fixture_sha256", "passed_count", "case_count")}
    now = datetime.now(UTC)
    if row is None:
        session.add(LocalRuleValidation(organization_id=organization_id, validated_at=now, **values))
    else:
        if row.fixture_sha256 != result["fixture_sha256"]:
            raise ValueError("Fixture identity changed; bump rule pack version.")
        row.validated_at = now
    return result
