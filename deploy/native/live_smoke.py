"""Native CI smoke with synthetic credentials and HTTPS indexer data only."""
import http.cookiejar
import json
from pathlib import Path
import subprocess
import os
import secrets
import sys
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener
from urllib.error import HTTPError

from deploy.native.demo import NoRedirect, environment, workspace
from deploy.native.live import wazuh_environment

STATE = Path("/home/aegis-native/live-state")
ACCOUNT = Path("/home/aegis-native/ci-account.json")
READER = Path("/home/aegis-native/ci-reader.json")
BASE = "http://127.0.0.1:8788"


def login(credentials, expected):
    client = build_opener(ProxyHandler({}), HTTPCookieProcessor(http.cookiejar.CookieJar()), NoRedirect())
    request = Request(BASE + "/api/v1/auth/login",
        data=json.dumps(credentials).encode(), method="POST",
        headers={"Content-Type": "application/json", "Origin": BASE})
    try:
        response = client.open(request, timeout=15)
    except HTTPError as error:
        response = error
    with response:
        assert response.status == expected
    return client


def main():
    data = json.loads(ACCOUNT.read_text())
    client = login({k: data[k] for k in ("email", "password")}, 200)
    for route in ("/api/v1/assets", "/api/v1/local/status"):
        with client.open(BASE + route, timeout=15) as response:
            assert response.status == 200
    assert len(list(STATE.glob("recovery-*.txt"))) == 1
    assert not (STATE / "native-demo.json").exists()
    _, app = environment(STATE, workspace(STATE, "live"), "live")
    app.update(wazuh_environment(READER))
    # Send an actual Celery message, not a direct invocation or mocked transport.
    code = """
from app.workers.tasks import sync_wazuh_alerts_task
from app.core.db import SessionLocal
from app.models.soc import AlertReference
from sqlalchemy import select, func
import time
sync_wazuh_alerts_task.delay()
for i in range(60):
    with SessionLocal() as db:
        count = db.scalar(select(func.count()).select_from(AlertReference).where(
            AlertReference.wazuh_alert_id == 'native-ci-alert'))
    if count == 1:
        break
    time.sleep(1)
else:
    raise RuntimeError('Synthetic HTTPS alert not ingested exactly once')
"""
    subprocess.run(["/opt/aegisbridge/apps/api/.venv/bin/python", "-c", code],
                   check=True, env=app, timeout=90)
    print("PASS Live account, authenticated routes and synthetic TLS alert ingestion")
    if "--recover" in sys.argv:
        old = list(STATE.glob("recovery-*.txt"))[0]
        original = old.read_text().strip()
        password = secrets.token_hex(24)
        path = STATE / "ci-reset.json"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as out:
            json.dump({"email": data["email"], "password": password, "key": original}, out)
        from deploy.native.recovery import reset
        replacement = reset(STATE, Path("/opt/aegisbridge/apps/api/.venv/bin/python"), path)
        assert replacement != old and replacement.read_text().strip() != original
        try:
            response = client.open(BASE + "/api/v1/auth/me", timeout=15)
        except HTTPError as error:
            response = error
        with response:
            assert response.status == 401
        login({"email": data["email"], "password": data["password"]}, 401)
        login({"email": data["email"], "password": password}, 200)
        # An old recovery key cannot be replayed.
        try:
            reset(STATE, Path("/opt/aegisbridge/apps/api/.venv/bin/python"), path)
        except subprocess.CalledProcessError:
            pass
        else:
            raise AssertionError("Consumed recovery key was accepted")
        print("PASS Live recovery rotation, old password rejection and old session revocation")


if __name__ == "__main__":
    main()
