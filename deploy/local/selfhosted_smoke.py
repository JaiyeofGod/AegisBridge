"""Exercise the legacy self-hosted deployment using disposable CI data only."""
import json
import os
import secrets
import subprocess
import tempfile
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

ROOT = Path(__file__).resolve().parents[2]
URL = "http://127.0.0.1:8080"
EMAIL = "operator@selfhosted.example"


def main():
    if os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("AEGIS_DISPOSABLE_CI") != "1":
        raise SystemExit("Refusing to run outside explicitly disposable hosted CI.")
    project = "ab-selfhosted-check-" + secrets.token_hex(8)
    password = secrets.token_hex(32)
    env = {k: v for k, v in os.environ.items() if not k.startswith(
        ("COMPOSE_", "POSTGRES_", "SESSION_", "S3_", "WAZUH_", "DOCKER_",
         "AEGIS_WEB_PORT", "THREAT_INTEL_SYNC_ENABLED", "VULNERABILITY_SYNC_ENABLED")
    )}

    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "test.env"
        path.write_text("".join(name + "=" + value + "\n" for name, value in {
            "POSTGRES_PASSWORD": secrets.token_hex(24),
            "SESSION_SECRET": secrets.token_hex(48),
            "S3_ACCESS_KEY": secrets.token_hex(16),
            "S3_SECRET_KEY": secrets.token_hex(32),
            "THREAT_INTEL_SYNC_ENABLED": "false",
            "VULNERABILITY_SYNC_ENABLED": "false",
            "WAZUH_ENABLED": "false",
            "AEGIS_WEB_PORT": "8080",
        }.items()))
        path.chmod(0o600)

        def run(*args, **kw):
            return subprocess.run(
                ["docker", "--context", "default", "compose", "-p", project,
                 "--env-file", str(path), "-f", str(ROOT / "compose.selfhosted.yaml"), *args],
                cwd=ROOT, env=env, check=True, text=True, **kw)

        def check_status(client, url, expected):
            try:
                with client.open(URL + url, timeout=15) as response:
                    assert response.status == expected, url
            except HTTPError as exc:
                assert exc.code == expected, url

        def login():
            client = build_opener(HTTPCookieProcessor(CookieJar()))
            check_status(client, "/api/v1/auth/me", 401)
            with client.open(Request(
                URL + "/api/v1/auth/login",
                data=json.dumps({"email": EMAIL, "password": password}).encode(),
                headers={"Content-Type": "application/json", "Origin": URL},
            ), timeout=20) as response:
                assert json.load(response)["email"] == EMAIL
                cookie = response.headers.get("Set-Cookie", "").lower()
                assert "httponly" in cookie and "samesite=lax" in cookie
                assert "no-store" in response.headers.get("Cache-Control", "")
            check_status(client, "/api/v1/auth/csrf", 200)
            check_status(client, "/api/v1/auth/me", 200)

        try:
            config = json.loads(run("config", "--format", "json", capture_output=True).stdout)
            assert config["networks"]["default"]["internal"] is True
            for name, service in config["services"].items():
                if name == "web":
                    assert len(service["ports"]) == 1
                    assert service["ports"][0]["host_ip"] == "127.0.0.1"
                else:
                    assert not service.get("ports"), name
                if name in {"api", "worker", "beat", "migrate"}:
                    for setting in ("WAZUH_ENABLED", "THREAT_INTEL_SYNC_ENABLED",
                                    "VULNERABILITY_SYNC_ENABLED"):
                        assert service["environment"][setting] == "false", setting
            print("PASS self-hosted private networking and disabled public feeds", flush=True)
            run("up", "--build", "--wait", "--wait-timeout", "480")
            client = build_opener()
            for route in ("/", "/assets", "/assets/AST-0001"):
                with client.open(URL + route, timeout=15) as response:
                    assert b'id="root"' in response.read(), route
                    assert response.headers.get("X-Content-Type-Options") == "nosniff"
                    policy = response.headers.get("Content-Security-Policy", "")
                    assert "fonts.googleapis.com" not in policy and "www.gstatic.com" not in policy
                    assert not response.headers.get("Strict-Transport-Security")
            with client.open(URL + "/api/v1/health/ready", timeout=15) as response:
                assert all(check["status"] == "ok" for check in json.load(response)["checks"])
            check_status(client, "/api/v1/auth/me", 401)
            print("PASS self-hosted routes, CSP, health and anonymous access", flush=True)
            run("exec", "-T", "api", "/app/apps/api/.venv/bin/python", "-c",
                "from app.core.config import get_settings; "
                "from app.core.production import require_self_hosted; "
                "require_self_hosted(get_settings())")
            # Test same image's security unit cases, without downloading development dependencies.
            run("exec", "-T", "api", "/app/apps/api/.venv/bin/python", "-c",
                "import sys; ns = {}; exec(compile(sys.stdin.read(), '<test>', 'exec'), ns); "
                "[fn() for name, fn in ns.items() if name.startswith('test_')]",
                input=(ROOT / "apps/api/tests/test_self_hosted_mode.py").read_text())
            run("exec", "-T", "api", "/app/apps/api/.venv/bin/python", "-c",
                "import os, sys; os.environ['BOOTSTRAP_ADMIN_EMAIL']='operator@selfhosted.example'; "
                "os.environ['BOOTSTRAP_ADMIN_PASSWORD']=sys.stdin.read().strip(); "
                "from app.bootstrap import main; main()", input=password)
            login()
            run("stop")
            run("up", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "480")
            login()
            print("PASS self-hosted authentication, CSRF and cached restart", flush=True)
        finally:
            run("down", "--volumes", "--remove-orphans")


if __name__ == "__main__":
    main()
