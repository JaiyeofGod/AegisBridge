"""Check fresh restricted telemetry through the locally launched Live UI API.

No endpoint credentials, alert records, or monitoring data are exported.
An operator supplies an existing benign test alert's Wazuh source ID.
"""
from datetime import datetime, timezone, timedelta
import getpass
import http.cookiejar
import json
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, ProxyHandler, Request, build_opener

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

BASE = "http://127.0.0.1:8788"


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Timestamp required")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timezone required")
    return parsed.astimezone(timezone.utc)


def fresh(value, since, now):
    try:
        return since <= timestamp(value) <= now + timedelta(seconds=60)
    except (ValueError, TypeError):
        return False


def evidence(polls, alerts, assets, source_id, agent, since, now):
    if not isinstance(polls, list):
        return False
    by_source = {row["source"]: row for row in polls}
    if any(key not in by_source or by_source[key]["state"] not in {"completed", "partial"}
           or not fresh(by_source[key].get("last_success_at"), since, now)
           for key in ("wazuh", "agents", "findings")):
        return False
    matches = [row for row in alerts["items"] if row.get("wazuh_alert_id") == source_id
               and row.get("source_agent_name") == agent and row.get("data_origin") == "wazuh"
               and row.get("source_of_record") == "wazuh" and row.get("stored_scope") == "selected_metadata"
               and fresh(row.get("observed_at"), since, now)
               and fresh(row.get("source_fetched_at"), since, now)]
    endpoints = [row for row in assets["items"] if row.get("hostname") == agent
                 and row.get("telemetry_status") == "active"
                 and fresh(row.get("telemetry_observed_at"), since, now)]
    return len(matches) == len(endpoints) == 1 and matches[0].get("asset_id") == endpoints[0].get("id")


def read(client, endpoint, data=None):
    request = Request(BASE + endpoint, data=None if data is None else json.dumps(data).encode(),
                      headers={"Content-Type": "application/json", "Origin": BASE},
                      method="GET" if data is None else "POST")
    with client.open(request, timeout=15) as response:
        raw = response.read(2 * 1024 ** 2 + 1)
        if response.status != 200 or len(raw) > 2 * 1024 ** 2:
            raise ValueError("Unexpected local API response")
        return json.loads(raw)


def verify(email, password, source_id, agent, since, timeout=900):
    now = datetime.now(timezone.utc)
    if (not re.fullmatch(r"[^\s\x00-\x1f]{1,64}", source_id)
            or not re.fullmatch(r"[^\x00-\x1f]{1,128}", agent)
            or not now - timedelta(hours=1) <= since <= now or not 1 <= timeout <= 1800):
        raise ValueError("Recent test start and exact Wazuh source alert/agent required")
    client = build_opener(ProxyHandler({}), HTTPCookieProcessor(http.cookiejar.CookieJar()), NoRedirect())
    account = read(client, "/api/v1/auth/login", {"email": email, "password": password})
    if account.get("email", "").casefold() != email.casefold():
        raise ValueError("Unexpected local operator account")
    deadline = time.monotonic() + timeout
    while True:
        try:
            polls = read(client, "/api/v1/local/monitoring")
            alerts = read(client, "/api/v1/alerts?" + urlencode({"search": source_id, "page_size": 100}))
            assets = read(client, "/api/v1/assets?" + urlencode({"search": agent, "page_size": 100}))
            if evidence(polls, alerts, assets, source_id, agent, since, datetime.now(timezone.utc)):
                print("PASS fresh alert, active endpoint, and successful alert/agent/vulnerability polls")
                return
        except HTTPError as e:
            if e.code not in {502, 503, 504}:
                raise
        except URLError:
            pass
        if time.monotonic() >= deadline:
            raise ValueError("Fresh matching telemetry not observed within timeout")
        time.sleep(min(10, max(0, deadline - time.monotonic())))


def interactive(alert_id, agent, since, timeout):
    if not sys.stdin.isatty():
        raise ValueError("Run locally in an interactive terminal")
    email = input("Local operator email: ").strip()
    password = getpass.getpass("Local operator password: ")
    verify(email, password, alert_id, agent, timestamp(since), timeout)
