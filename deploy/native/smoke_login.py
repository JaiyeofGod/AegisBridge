"""Read-only authenticated check with the synthetic native Demo account."""
import http.cookiejar
import json
from pathlib import Path
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

from deploy.native.demo import NoRedirect


def verify_login(state: Path):
    values = json.loads((state / "native-demo.json").read_bytes())
    base = "http://127.0.0.1:8787"
    jar = http.cookiejar.CookieJar()
    client = build_opener(ProxyHandler({}), HTTPCookieProcessor(jar), NoRedirect())
    account = "amara.okonkwo@aegisbridge.example"
    request = Request(base + "/api/v1/auth/login",
                      data=json.dumps({"email": account, "password": values["admin"]}).encode(),
                      headers={"Content-Type": "application/json", "Origin": base}, method="POST")
    with client.open(request, timeout=15) as response:
        result = json.loads(response.read(100_000))
        if response.status != 200 or result["email"] != account:
            raise RuntimeError("Unexpected native Demo account")
    with client.open(base + "/api/v1/assets", timeout=15) as response:
        if response.status != 200:
            raise RuntimeError("Native authenticated asset request failed")
    print("PASS native Demo authentication and asset API")


if __name__ == "__main__":
    verify_login(Path("/home/aegis-native/state"))
