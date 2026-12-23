"""Validate a bounded operator-licensed control reference catalog."""
import hashlib
import json
import re


def framework_rows(content, digest):
    raw = content.encode("utf-8")
    if len(raw) > 500_000 or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Framework digest mismatch.")
    data = json.loads(raw)
    if not isinstance(data, list) or not 1 <= len(data) <= 500:
        raise ValueError("Expected 1–500 control references.")
    seen = set()
    rows = []
    for row in data:
        if not isinstance(row, dict) or set(row) != {"code", "title", "family"}:
            raise ValueError("Unexpected fields.")
        code, title, family = row["code"], row["title"], row["family"]
        if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9()._-]{1,32}", code) or code in seen:
            raise ValueError("Invalid or duplicate control reference.")
        if not isinstance(title, str) or not title.strip() or len(title) > 200 or any(ord(c) < 32 for c in title):
            raise ValueError("Invalid title.")
        if family is not None and (not isinstance(family, str) or not family.strip() or len(family) > 64 or any(ord(c) < 32 for c in family)):
            raise ValueError("Invalid family.")
        rows.append({"code": code, "title": title.strip(), "family": family.strip() if family else None})
        seen.add(code)
    return rows


def sigma_report(content, digest):
    raw = content.encode("utf-8")
    if len(raw) > 100_000 or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Sigma report digest mismatch.")
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) != {"format", "rules_sha256", "events_sha256", "engine_version", "event_count", "rules"} or data["format"] != "sigma-review-v1":
        raise ValueError("Invalid Sigma review manifest.")
    if (not all(isinstance(data[k], str) and re.fullmatch(r"[a-f0-9]{64}", data[k]) for k in ("rules_sha256","events_sha256"))
            or not isinstance(data["engine_version"], str) or not re.fullmatch(r"[A-Za-z0-9.+-]{1,32}", data["engine_version"])
            or type(data["event_count"]) is not int or not 1 <= data["event_count"] <= 1000
            or not isinstance(data["rules"], list) or not 1 <= len(data["rules"]) <= 100):
        raise ValueError("Invalid Sigma engine or coverage metadata.")
    seen = set()
    for row in data["rules"]:
        if (not isinstance(row, dict) or set(row) != {"id", "matches"} or not isinstance(row["id"], str)
                or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", row["id"])
                or row["id"] in seen or type(row["matches"]) is not int or not 0 <= row["matches"] <= 100_000):
            raise ValueError("Invalid rule identity or count.")
        seen.add(row["id"])
    return data
