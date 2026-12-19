"""Validate local scanner exports before opening a write transaction."""

import csv
import io
import json
import re

HOST = re.compile(r"[a-z0-9][a-z0-9_.:-]{0,119}", re.I)
CVE = re.compile(r"CVE-[0-9]{4}-[0-9]{4,20}")


def parse_report(raw: str) -> list[tuple[str, str, str]]:
    content = raw.lstrip("\ufeff \n\t\r")
    rows = (
        json.loads(content)
        if content.startswith(("[", "{"))
        else list(csv.DictReader(io.StringIO(content)))
    )
    if isinstance(rows, dict):
        rows = rows.get("hits", {}).get("hits") if isinstance(rows.get("hits"), dict) else None
    if not isinstance(rows, list) or not 1 <= len(rows) <= 1000:
        raise ValueError("Expected 1–1000 rows.")
    result = {}
    for item in rows:
        if not isinstance(item, dict):
            raise ValueError("Invalid row.")
        data = item.get("_source", item)
        if not isinstance(data, dict):
            raise ValueError("Invalid source.")
        agent, vuln = data.get("agent", {}), data.get("vulnerability", {})
        if not isinstance(agent, dict) or not isinstance(vuln, dict):
            raise ValueError("Invalid Wazuh fields.")
        host = data.get("hostname") or agent.get("name")
        cve = data.get("cve") or vuln.get("id")
        title = data.get("title") or cve
        if not all(isinstance(value, str) for value in (host, cve, title)):
            raise ValueError("Missing host or CVE.")
        host, cve, title = host.strip().lower(), cve.strip().upper(), title.strip()
        if not HOST.fullmatch(host) or not CVE.fullmatch(cve):
            raise ValueError("Invalid host or CVE.")
        if not 1 <= len(title) <= 200 or not title.isprintable():
            raise ValueError("Invalid title.")
        result.setdefault((host, cve), title)
    return [(host, cve, title) for (host, cve), title in result.items()]
