"""Exercise the demo through its public loopback port without logging credentials."""
import json
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.request import HTTPCookieProcessor, Request, build_opener

base = "http://127.0.0.1:8787"
client = build_opener(HTTPCookieProcessor(CookieJar()))
env = Path(".env.aegis-demo.local").read_text().splitlines()
password = next(line.split("=", 1)[1] for line in env if line.startswith("DEMO_ADMIN="))
assert b'id="root"' in client.open(base, timeout=10).read()
health = json.load(client.open(base + "/api/v1/health/ready", timeout=10))
assert all(check["status"] == "ok" for check in health["checks"]), health
email = "amara.okonkwo@aegisbridge.example"
request = Request(base + "/api/v1/auth/login",
                  data=json.dumps({"email": email, "password": password}).encode(),
                  headers={"Content-Type": "application/json", "Origin": base})
assert json.load(client.open(request, timeout=15))["email"] == email
assert client.open(base + "/api/v1/auth/csrf", timeout=10).status == 200
print("Web, storage, database, queue and authenticated session checks passed.")
