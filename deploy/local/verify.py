"""Read-only post-deployment checks. Requires only Python's standard library."""

import json
import subprocess
import time
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Bundle(HTMLParser):
    source = None

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "script" and data.get("type") == "module":
            self.source = data.get("src")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def verify(mode, opener=None):
    base = "http://127.0.0.1:" + {"demo": "8787", "live": "8788"}[mode]
    client = opener or build_opener(ProxyHandler({}), NoRedirect())
    started = time.monotonic()

    def get(path, expected=200):
        try:
            response = client.open(base + path, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            check(
                response.status == expected, f"{path} returned HTTP {response.status}"
            )
            return response.read(2_000_000)

    html = get("/signin").decode()
    check('id="root"' in html, "Missing sign-in app root")
    bundle = Bundle()
    bundle.feed(html)
    check(
        bundle.source and bundle.source.startswith("/assets/"),
        "Missing JavaScript entry",
    )
    # This SPA route shares its name with the directory containing Vite bundles.
    # A redirect to /assets/ or a directory listing must fail the local check.
    inventory = get("/assets").decode()
    inventory_bundle = Bundle()
    inventory_bundle.feed(inventory)
    check(
        'id="root"' in inventory and inventory_bundle.source == bundle.source,
        "Asset inventory did not serve the application shell",
    )
    script = get(bundle.source)
    check(
        len(script) > 100 and not script.lstrip().startswith(b"<"),
        "Invalid JavaScript entry",
    )
    check(json.loads(get("/api/v1/health/live"))["status"] == "ok", "API unavailable")
    ready = json.loads(get("/api/v1/health/ready"))
    check(ready["status"] == "ready", "API not ready")
    services = {item["name"]: item["status"] for item in ready["checks"]}
    for service in ("postgresql", "redis", "object_storage"):
        check(services.get(service) == "ok", f"{service} unavailable")
    check(
        json.loads(get("/api/v1/auth/session"))["authenticated"] is False,
        "Unexpected session",
    )
    get("/api/v1/auth/me", 401)
    get("/api/v1/assets", 401)
    get("/api/v1/local/status", 401 if mode == "live" else 404)
    print(
        f"PASS {mode} ({time.monotonic() - started:.1f}s) UI, API, storage and access checks"
    )


def post_deploy(mode, run):
    try:
        required = {"postgres", "valkey", "seaweedfs", "api", "worker", "web"}
        if mode == "live":
            required.add("scheduler")
        running = run(["ps", "--status", "running", "--services"], capture_output=True)
        missing = required.difference(running.stdout.split())
        check(not missing, "Missing services: " + ", ".join(sorted(missing)))
        run(
            [
                "exec",
                "-T",
                "api",
                "/app/apps/api/.venv/bin/alembic",
                "current",
                "--check-heads",
            ],
            capture_output=True,
        )
        verify(mode)
    except subprocess.CalledProcessError as error:
        raise SystemExit(
            f"Smoke test failed ({mode}): Compose or migration check failed. "
            f"Check start.py logs --mode {mode}"
        ) from error
    except (URLError, OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(
            f"Smoke test failed ({mode}): {error}. Check start.py logs --mode {mode}"
        ) from None
