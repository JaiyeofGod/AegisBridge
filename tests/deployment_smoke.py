"""Disposable Docker + Playwright checks. Run only on a dedicated test host."""

import html
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deploy.local import network_watch, passive_router
from deploy.local.verify import check, post_deploy
from deploy.local.wazuh import ensure_ca_directory

OUT = ROOT / "smoke-results"
BASE = "http://127.0.0.1:8788"
EMAIL = "operator@smoke.example"
DEMO = "amara.okonkwo@aegisbridge.example"
REPORT = {"content": "hostname,cve,title\nsmoke-host,CVE-2025-1234,Upgrade sentinel"}
STEPS = []


@contextmanager
def step(label):
    start = time.monotonic()
    status = "FAIL"
    print(label, flush=True)
    try:
        yield
        status = "PASS"
    finally:
        STEPS.append(f"{status} | {label} | {time.monotonic() - start:.1f}s")
        summary = "Result | Check | Duration\n---|---|---\n" + "\n".join(STEPS)
        (OUT / "summary.md").write_text(summary + "\n")
        links = "".join(
            f'<li><a href="{p.name}">{p.name}</a></li>'
            for p in OUT.iterdir()
            if re.fullmatch(r"[A-Za-z0-9_.-]+\.(png|webm|zip)", p.name)
        )
        (OUT / "index.html").write_text(
            '<!doctype html><meta charset="utf-8"><title>AegisBridge smoke report</title>'
            "<style>body{font:16px system-ui;margin:5%;color:#17324a}pre{line-height:2}</style>"
            "<h1>AegisBridge deployment checks</h1><pre>"
            + html.escape(summary)
            + "</pre><ul>"
            + links
            + "</ul>"
        )


class Stack:
    def __init__(self, mode, folder):
        self.mode = mode
        self.project = "abcheck-" + secrets.token_hex(10)
        self.password = secrets.token_hex(32)
        self.file = folder / self.project
        prefix = mode.upper()
        values = {key: secrets.token_hex(32) for key in ("DB", "SESSION", "STORAGE")}
        if mode == "demo":
            values["ADMIN"] = self.password
        self.file.write_text("".join(f"{prefix}_{k}={v}\n" for k, v in values.items()))
        self.filename = "live.yaml" if mode == "live" else "compose.yaml"
        self.root = ROOT

    def run(self, parts, **kwargs):
        config = self.root / "deploy/local" / self.filename
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("DEMO_", "LIVE_", "COMPOSE_"))
        }
        return subprocess.run(
            [
                "docker",
                "compose",
                "-p",
                self.project,
                "--env-file",
                str(self.file),
                "-f",
                str(config),
                *parts,
            ],
            env=env,
            cwd=self.root,
            check=True,
            text=True,
            **kwargs,
        )

    def up(self, source):
        self.root = source
        if self.mode == "live":
            ensure_ca_directory(source)
        self.run(["up", "--build", "--wait", "--wait-timeout", "480"])
        post_deploy(self.mode, self.run)

    def account(self, action, payload, reject=False):
        try:
            self.run(
                [
                    "exec",
                    "-T",
                    "api",
                    "/app/apps/api/.venv/bin/python",
                    "-m",
                    "app.local_account",
                    action,
                ],
                input=json.dumps(payload),
                capture_output=True,
            )
        except subprocess.CalledProcessError as exc:
            if reject and "did not match" in exc.stderr:
                return
            raise RuntimeError(f"Console {action} failed") from None
        check(not reject, "Spent key accepted")


@contextmanager
def deployment(mode, folder):
    stack = Stack(mode, folder)
    try:
        yield stack
    finally:
        stack.root = ROOT
        with step(f"Remove disposable {mode} stack"):
            stack.run(["down", "--volumes", "--remove-orphans", "--rmi", "local"])


@contextmanager
def baseline(folder):
    before = os.environ.get("BEFORE_SHA", "")
    if not re.fullmatch("[0-9a-f]{40}", before) or set(before) == {"0"}:
        before = "HEAD^"
    path = folder / "previous"
    exists = subprocess.run(
        ["git", "cat-file", "-e", before + ":deploy/local/live.yaml"],
        check=False,
        cwd=ROOT,
        capture_output=True,
    )
    if exists.returncode:
        print("No compatible previous Live deployment. Checking same-version rebuild.")
        yield ROOT
        return
    subprocess.run(
        ["git", "worktree", "add", "--detach", str(path), before], cwd=ROOT, check=True
    )
    try:
        yield path
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(path)], cwd=ROOT, check=True
        )


def login(client, email, password, status=200):
    response = client.post(
        "/api/v1/auth/login", data={"email": email, "password": password}
    )
    check(
        response.status == status,
        f"Login expected {status}, received {response.status}",
    )
    if status == 200:
        check(response.json()["email"] == email, "Wrong account")
        return {"X-CSRF-Token": response.json()["csrf_token"]}


def import_report(client, headers, added):
    reply = client.post("/api/v1/local/findings", headers=headers, data=REPORT)
    check(
        reply.status == 200 and reply.json() == {"added": added, "unique": 1},
        "Import count mismatch",
    )


def offline_scene_test(pw, renderer):
    """Use software rendering only in the disposable browser, never on user devices."""
    flags = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
    if renderer == "webgpu":
        flags += ["--enable-unsafe-webgpu", "--use-vulkan=swiftshader", "--enable-features=Vulkan"]
    browser = pw.chromium.launch(args=flags)
    context = browser.new_context(
        base_url=BASE, reduced_motion="no-preference",
        viewport={"width": 1440, "height": 960},
    )
    if renderer == "webgl":
        context.add_init_script("""(() => {
            Object.defineProperty(navigator, 'gpu', {value: undefined});
            const getContext = HTMLCanvasElement.prototype.getContext;
            HTMLCanvasElement.prototype.getContext = function(type, options) {
                // Disposable browser only.
                if (type === 'webgl2' && options?.failIfMajorPerformanceCaveat) {
                    return getContext.call(this, type, {...options, failIfMajorPerformanceCaveat: false});
                }
                return getContext.call(this, type, options);
            };
        })()""")
    else:
        context.add_init_script("""Object.defineProperty(GPUAdapterInfo.prototype, 'isFallbackAdapter', {
            get: () => false
        })""")
    external = []
    loaded = set()
    scene_errors = []

    def local_only(route):
        if route.request.url.startswith((BASE + "/", "blob:", "data:", "about:")):
            route.continue_()
        else:
            external.append(route.request.url.split("?")[0])
            route.abort()

    context.route("**/*", local_only)
    page = context.new_page()
    page.on("response", lambda response: loaded.add(response.url) if response.ok else None)
    page.on("console", lambda message: scene_errors.append(message.text)
            if message.type == "error" and ("[spline]" in message.text or "file format" in message.text) else None)
    try:
        page.goto("/signin")
        page.locator('[data-testid="signin-spline-scene"][data-scene-status="ready"]').wait_for(
            timeout=90000
        )
        canvas = page.locator('[data-testid="signin-spline-scene"] canvas')
        canvas.wait_for()
        check(page.locator('[data-testid="signin-spline-scene"]').get_attribute("data-renderer") == renderer,
              "Unexpected Spline backend")
        if renderer == "webgpu":
            check(page.evaluate("async () => !!(await navigator.gpu?.requestAdapter())"),
                  "Disposable WebGPU adapter unavailable")
        else:
            check(page.evaluate("() => !navigator.gpu"), "WebGPU was not disabled for WebGL test")
        page.wait_for_function("""() => {
            const canvas = document.querySelector('[data-testid="signin-spline-scene"] canvas');
            return canvas && canvas.clientWidth > 0 && canvas.clientHeight > 0;
        }""")
        page.wait_for_function("""() => {
            const live = document.querySelector(\'[data-testid="signin-spline-scene"] .duration-700\');
            return live && getComputedStyle(live).opacity === "1";
        }""")
        before = canvas.screenshot()
        bounds = canvas.bounding_box()
        check(bounds is not None, "Scene canvas missing")
        page.mouse.move(bounds["x"] + bounds["width"] / 2, bounds["y"] + bounds["height"] / 2)
        page.mouse.down()
        page.mouse.move(bounds["x"] + bounds["width"] / 2 + 100,
                        bounds["y"] + bounds["height"] / 2 + 15, steps=12)
        page.mouse.up()
        page.wait_for_timeout(300)
        after = canvas.screenshot()
        check(before != after, "Scene image did not change after orbit input")
        check(not external, f"Scene attempted external requests: {external[:5]}")
        check(not scene_errors, f"Spline renderer errors: {scene_errors[:5]}")
        check(BASE + "/scenes/spline-runtime/draco_decoder.wasm" in loaded,
              "Local Draco WASM was not loaded")
        check(BASE + "/scenes/spline-runtime/draco_wasm_wrapper.js" in loaded,
              "Local Draco wrapper was not loaded")
        page.screenshot(path=str(OUT / f"offline-signin-{renderer}.png"))
    finally:
        context.close()
        browser.close()


def no_gpu_scene_test(pw, broken_scene=False):
    """Verify actual no-GPU and failed asset loading, not just a mock React exception."""
    browser = pw.chromium.launch(args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
    context = browser.new_context(
        base_url=BASE, reduced_motion="no-preference", viewport={"width": 1440, "height": 960}
    )
    # Evaluate an invoked expression, not an inert function declaration.
    context.add_init_script("""(() => {
        Object.defineProperty(navigator, 'gpu', {value: undefined});
        const getContext = HTMLCanvasElement.prototype.getContext;
        HTMLCanvasElement.prototype.getContext = function(type, options) {
            if (type === 'webgl2' && options?.failIfMajorPerformanceCaveat) {
                if (BROKEN) return getContext.call(this, type, {...options, failIfMajorPerformanceCaveat: false});
                return null;
            }
            return getContext.call(this, type, options);
        };
    })()""".replace("BROKEN", "true" if broken_scene else "false"))
    if broken_scene:
        context.route("**/*.splinecode", lambda route: route.fulfill(status=404, body="missing"))
    page = context.new_page()
    try:
        page.goto("/signin")
        scene = page.locator('[data-testid="signin-spline-scene"][data-scene-status="error"]')
        scene.wait_for(timeout=30000)
        check(page.evaluate("() => !navigator.gpu"), "GPU probe override was not executed")
        slider = scene.get_by_role("slider", name="Rotate artwork preview")
        slider.wait_for()
        check(scene.locator("canvas").count() == 0, "Failed renderer retained a canvas")
        check(slider.get_attribute("data-frame") == "0", "Unexpected initial orbit frame")
        before = slider.screenshot()
        bounds = slider.bounding_box()
        check(bounds is not None and bounds["width"] > 100, "Orbit preview is not visible")
        x, y = bounds["x"] + bounds["width"] / 2, bounds["y"] + bounds["height"] / 2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x - 70, y, steps=5)
        page.mouse.up()
        check(slider.get_attribute("data-frame") == "5", "Offline drag did not rotate original artwork")
        check(before != slider.screenshot(), "Offline artwork pixels did not change")
        slider.focus()
        page.keyboard.press("Home")
        check(slider.get_attribute("data-frame") == "0", "Keyboard orbit reset failed")
        page.screenshot(path=str(OUT / ("failed-scene-signin.png" if broken_scene else "no-gpu-signin.png")))
    finally:
        context.close()
        browser.close()


def inventory_pagination_browser(page):
    """Only intercept disposable inventory list responses, never live data."""
    original = page.request.get(BASE + "/api/v1/assets?page=1&page_size=1")
    check(original.status == 200 and original.json()["items"], "Missing disposable asset fixture")
    template = original.json()["items"][0]
    synthetic = [
        {**template, "hostname": f"inventory-ui-{i:04}", "name": f"inventory-ui-{i:04}",
         "id": f"AST-CI-{i:04}"}
        for i in range(1, 1252)
    ]
    pattern = re.compile(r"/api/v1/assets(?:\?.*)?$")

    def respond(route):
        params = parse_qs(urlsplit(route.request.url).query)
        number = int(params.get("page", ["1"])[0])
        size = int(params.get("page_size", ["100"])[0])
        search = params.get("search", [""])[0].lower()
        rows = [row for row in synthetic if search in row["hostname"].lower()]
        offset = (number - 1) * size
        route.fulfill(status=200, json={"page": number, "page_size": size, "total": len(rows),
                                        "items": rows[offset:offset + size]})

    page.route(pattern, respond)
    try:
        page.goto("/assets")
        page.get_by_text("Page 1 of 13", exact=True).wait_for()
        check(page.get_by_role("button", name="Previous page").is_disabled(), "First page previous enabled")
        for number in range(2, 14):
            page.get_by_role("button", name="Next page").click()
            page.get_by_text(f"Page {number} of 13", exact=True).wait_for()
        page.get_by_text("inventory-ui-1251", exact=False).first.wait_for()
        check(page.get_by_role("button", name="Next page").is_disabled(), "Last page next enabled")
        check(page.get_by_text("inventory-ui-0001", exact=False).count() == 0, "Old page rows retained")
        page.get_by_role("button", name="Previous page").click()
        page.get_by_text("Page 12 of 13", exact=True).wait_for()
        page.get_by_role("searchbox", name="Search records").fill("inventory-ui-1251")
        page.get_by_text("inventory-ui-1251", exact=False).first.wait_for()
        check(page.get_by_role("button", name="Previous page").count() == 0, "Search did not reset pagination")
        print("PASS inventory browser pagination through 1251 records and filter reset")
    finally:
        page.unroute(pattern, respond)


def browser_test(pw, password):
    browser = pw.chromium.launch()
    context = browser.new_context(
        base_url=BASE,
        record_video_dir=str(OUT),
        reduced_motion="reduce",
        viewport={"width": 1440, "height": 960},
    )
    external = []
    def local_only(route):
        if route.request.url.startswith((BASE + "/", "blob:", "data:", "about:")):
            route.continue_()
        else:
            external.append(1)
            route.abort()
    context.route("**/*", local_only)
    page = context.new_page()
    page.set_default_timeout(20000)
    traced = False
    failed = True
    errors = []
    page.on(
        "pageerror",
        lambda exc: errors.append(type(exc).__name__ + " on " + page.url.split("?")[0]),
    )
    page.on(
        "response",
        lambda r: (
            errors.append(str(r.status) + " " + r.url.split("?")[0])
            if r.status >= 500
            else None
        ),
    )
    try:
        page.goto("/signin")
        email_field = page.get_by_label("Work email", exact=True)
        password_field = page.get_by_label("Password", exact=True)
        email_field.focus()
        page.keyboard.press("Tab")
        check(password_field.evaluate("el => el === document.activeElement"), "Sign-in keyboard order")
        email_field.fill(EMAIL)
        check(page.get_by_test_id("dev-email-hint").count() == 0, "Demo hint visible")
        page.locator('input[name="password"]').fill(password)
        page.get_by_role("button", name="Continue with email").click()
        page.wait_for_url("**/overview")
        context.tracing.start(screenshots=True, snapshots=True)
        traced = True
        for route in ("overview", "assets", "vulnerabilities", "soc"):
            if route != "overview":
                response = page.goto("/" + route)
                check(
                    response
                    and response.status == 200
                    and response.request.redirected_from is None,
                    f"Unexpected redirect or status at /{route}",
                )
            page.get_by_test_id(route + "-page").wait_for()
            page.get_by_test_id("last-successful-fetch").first.wait_for()
            if route == "assets":
                page.get_by_test_id("monitoring-status").wait_for()
                page.get_by_text("Device monitoring", exact=True).wait_for()
                page.get_by_test_id("health-history").wait_for()
                guide = page.get_by_test_id("add-device-guide")
                guide.locator("summary").click()
                add = guide.get_by_test_id("prepare-device")
                name = page.get_by_label("Unique device name")
                consent = page.get_by_role("checkbox", name="I own or administer", exact=False)
                name.fill("unsafe;name")
                consent.check()
                check(add.is_disabled(), "Unsafe name enabled registration")
                check(page.get_by_test_id("device-register-command").count() == 0,
                      "Unsafe name produced a registration command")
                name.fill("ci-endpoint")
                check(page.get_by_test_id("device-register-command").count() == 0,
                      "Registration command without approval")
                check(add.is_disabled(), "Registration enabled without approval")
                consent.check()
                check(add.is_enabled(), "Approved valid endpoint did not enable registration")
                check(page.get_by_test_id("device-register-command").count() == 0,
                      "Registration command shown before explicit Add device action")
                add.click()
                check("--name ci-endpoint --apply" in page.get_by_test_id("device-register-command").inner_text(),
                      "Registration command missing")
                page.get_by_role("button", name="Copy registration command").wait_for()
                page.get_by_role("button", name="Copy enrollment command").wait_for()
                check("ci-endpoint.key" in page.get_by_test_id("device-enroll-command").inner_text(),
                      "Linux key import command missing")
                consent.uncheck()
                check(add.is_disabled(), "Revoked approval did not disable registration")
                check(page.get_by_test_id("device-register-command").count() == 0,
                      "Revoked approval left a registration command visible")
                consent.check()
                check(page.get_by_test_id("device-register-command").count() == 0,
                      "Reapproval bypassed explicit Add device action")
                add.click()
                page.get_by_test_id("device-register-command").wait_for()
                page.get_by_label("Device operating system").select_option("windows")
                page.get_by_label("Manager lab IPv4").fill("192.168.56.10;bad")
                page.get_by_label("Endpoint lab IPv4").fill("192.168.56.11")
                consent.check()
                check(add.is_disabled(), "Invalid remote manager enabled registration")
                check(page.get_by_test_id("device-enroll-command").count() == 0,
                      "Invalid remote manager generated a command")
                page.get_by_label("Manager lab IPv4").fill("192.168.56.10")
                consent.check()
                add.click()
                check("--agent-ip 192.168.56.11" in page.get_by_test_id("device-register-command").inner_text(),
                      "Remote registration missing source address")
                check("windows-agent.ps1" in page.get_by_test_id("device-enroll-command").inner_text() and "-Download" in page.get_by_test_id("device-enroll-command").inner_text(),
                      "Native PowerShell setup command missing")
                page.get_by_label("Device operating system").select_option("macos")
                consent.check()
                add.click()
                check("agent setup --download" in page.get_by_test_id("device-enroll-command").inner_text(),
                      "macOS setup command missing")
                check("read -r KEY_FILE" in page.get_by_test_id("device-enroll-command").inner_text(),
                      "Local key file prompt missing")
                check("--manager-ip 192.168.56.10" in page.get_by_test_id("device-enroll-command").inner_text(),
                      "macOS remote manager argument missing")
                guide.get_by_role("button", name="Clear", exact=True).click()
                check(name.input_value() == "", "Clear did not reset endpoint name")
                check(guide.get_by_label("Device operating system").input_value() == "linux",
                      "Clear did not reset endpoint platform")
                check(not consent.is_checked() and add.is_disabled(),
                      "Clear did not reset approval")
                check(page.get_by_test_id("device-register-command").count() == 0
                      and page.get_by_test_id("device-enroll-command").count() == 0,
                      "Clear left enrollment commands visible")
                inventory_pagination_browser(page)
            if route == "soc":
                page.get_by_text("Wazuh level 7", exact=True).first.wait_for()
                page.get_by_text("CI disposable authentication event", exact=True).first.wait_for()
            if route == "vulnerabilities":
                page.get_by_text("CVE-2025-1234", exact=False).first.wait_for()
        for route in (
            "governance",
            "risks",
            "incidents",
            "threat-intelligence",
            "cyber-range",
            "reports",
            "administration",
            "account/profile",
        ):
            page.goto("/" + route)
            page.locator("main").first.wait_for()
            check(page.url == BASE + "/" + route, "Unexpected navigation")
        page.get_by_role("link", name="Local workflows").click()
        page.get_by_test_id("local-operations-page").wait_for()
        page.get_by_role("button", name="Access governance").click()
        page.get_by_role("form", name="View access requests").get_by_role("button", name="Load").click()
        page.get_by_role("status").filter(has_text="Operation completed.").wait_for()
        check(not external, "Browser attempted an external request during Live navigation")
        check(not errors, f"Browser or server errors: {errors[:5]}")
        failed = False
    finally:
        try:
            if failed:
                page.screenshot(path=str(OUT / "failure.png"))
            if traced:
                context.tracing.stop(path=str(OUT / "trace.zip") if failed else None)
        finally:
            context.close()
            browser.close()
            if not failed:
                for video in OUT.glob("*.webm"):
                    video.unlink()


def local_assurance_smoke(pw, stack):
    """Limited DAST and actual container boundary inventory on disposable stack."""
    client = pw.request.new_context(base_url=BASE)
    try:
        for path in ("/api/v1/auth/me", "/api/v1/administration/users", "/api/v1/evidence/EV-0001",
                     "/api/v1/assets", "/api/v1/local/workflows/controls/profile"):
            response = client.get(path)
            check(response.status == 401, f"Expected authentication denial for {path}, got HTTP {response.status}")
            check("nosniff" in response.headers.get("x-content-type-options", ""), "Missing content-type guard")
        session = client.get("/api/v1/auth/session")
        check("no-store" in session.headers.get("cache-control", ""), "Session response cacheable")
        page = client.get("/signin")
        check("deny" in page.headers.get("x-frame-options", "").lower(), "Missing frame protection")
        check("connect-src 'self'" in page.headers.get("content-security-policy", ""), "Missing local connection policy")
        cors = client.fetch("/api/v1/auth/login", method="OPTIONS", headers={
            "Origin": "https://unauthorized.invalid", "Access-Control-Request-Method": "POST"})
        check(cors.status == 400, f"Expected CORS preflight rejection, got HTTP {cors.status}")
        check("access-control-allow-origin" not in cors.headers, "Untrusted CORS origin allowed")
    finally:
        client.dispose()
    network = stack.project + "_default"
    internal = subprocess.check_output(["docker", "network", "inspect", network, "--format", "{{.Internal}}"], text=True).strip()
    check(internal == "true", "Backend network is not internal")
    for service in ("api", "worker", "scheduler", "postgres", "valkey", "seaweedfs"):
        cid = stack.run(["ps", "-q", service], capture_output=True).stdout.strip()
        check(bool(re.fullmatch(r"[0-9a-f]{12,64}", cid)), "Missing disposable service")
        networks = json.loads(subprocess.check_output(
            ["docker", "inspect", cid, "--format", "{{json .NetworkSettings.Networks}}"], text=True))
        check(set(networks) == {network}, "Backend attached outside internal network")
        ports = json.loads(subprocess.check_output(
            ["docker", "inspect", cid, "--format", "{{json .HostConfig.PortBindings}}"], text=True))
        check(not ports, "Backend service publishes a host port")
    stack.run(["exec", "-T", "api", "/app/apps/api/.venv/bin/python", "-c",
               "import socket; assert socket.getaddrinfo('postgres', 5432); assert socket.getaddrinfo('valkey', 6379)"])
    print("PASS limited loopback DAST, internal backend network, no backend published ports and local DNS")


def suite(pw, folder):
    with (
        deployment("demo", folder) as demo,
        step("Fresh Demo installation and authentication"),
    ):
        demo.up(ROOT)
        sample = pw.request.new_context(base_url="http://127.0.0.1:8787")
        login(sample, DEMO, demo.password)
        check(sample.get("/api/v1/local/status").status == 404, "Live API in Demo")
        sample.dispose()
    with deployment("live", folder) as live:
        key = secrets.token_hex(32)
        account = {
            "email": EMAIL,
            "password": live.password,
            "new_key": key,
            "name": "Smoke",
            "organization": "Test lab",
        }
        with baseline(folder) as previous:
            with step("Baseline Live install and first administrator"):
                live.up(previous)
                live.account("setup", account)
            with step("Isolation, permissions and import"):
                api = pw.request.new_context(base_url=BASE)
                login(api, DEMO, demo.password, 401)
                headers = login(api, EMAIL, live.password)
                check(
                    api.post("/api/v1/local/findings", data=REPORT).status == 403,
                    "CSRF missing",
                )
                import_report(api, headers, 1)
                api.dispose()
                live.run(["down"])
        with step("Upgrade and retain the administrator and existing finding"):
            live.up(ROOT)
            api = pw.request.new_context(base_url=BASE)
            headers = login(api, EMAIL, live.password)
            import_report(api, headers, 0)
        with step("Live startup security guards"):
            live.run(
                ["exec", "-T", "api", "/app/apps/api/.venv/bin/python", "-"],
                input="""from app.core.config import get_settings
from app.core.production import require_local_live, LocalLiveConfigError
from app.main import create_app
settings = get_settings()
assert settings.is_local_live() and settings.login_rate_limit_active()
require_local_live(settings)
assert create_app().openapi_url is None
for update in (
    {"session_secret": "CHANGE_ME_" + "x" * 40},
    {"trusted_hosts": "*"},
    {"cors_origins": "https://public.example"},
    {"aegis_dev_admin_password": "disposable"},
    {"s3_endpoint_url": "https://public.example"},
    {"database_url": "postgresql://aegis:dummy@public.example/aegis"},
    {"redis_url": "redis://public.example:6379/0"},
    {"wazuh_enabled": True, "wazuh_verify_tls": False},
    {"vulnerability_sync_enabled": True},
    {"threat_intel_sync_enabled": True},
):
    try:
        require_local_live(settings.model_copy(update=update))
    except LocalLiveConfigError:
        continue
    raise AssertionError("Unsafe Live setting accepted")
print("PASS hardened Live startup guards")
""",
            )
        with step("Recovery, revoked sessions and key replay"):
            new = secrets.token_hex(32)
            change = {
                "email": EMAIL,
                "password": new,
                "key": key,
                "new_key": secrets.token_hex(32),
            }
            live.account("reset", change)
            check(api.get("/api/v1/auth/me").status == 401, "Session still valid")
            live.account("reset", change, reject=True)
            login(api, EMAIL, live.password, 401)
            headers = login(api, EMAIL, new)
            check(
                api.post("/api/v1/auth/logout", headers=headers).status == 200,
                "Logout failed",
            )
            check(
                api.get("/api/v1/auth/me").status == 401,
                "Logout did not revoke session",
            )
            api.dispose()
        with step("Mocked Wazuh inventory and vulnerability sync"):
            live.run(
                ["exec", "-T", "api", "/app/apps/api/.venv/bin/python", "-"],
                input=(ROOT / "tests/local_live_smoke.py").read_text(),
            )
        with step("Cached Live startup without rebuild or registry pull"):
            live.run(["down"])
            live.run(["up", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "480"])
            post_deploy("live", live.run)
        with step("Local security boundary, DNS and read-only DAST"):
            local_assurance_smoke(pw, live)
        with step("Wazuh metadata recovery and alert deduplication"):
            live.run(
                ["exec", "-T", "api", "/app/apps/api/.venv/bin/python", "-"],
                input=(ROOT / "tests/wazuh_metadata_smoke.py").read_text(),
            )
        with step("Offline WebGPU sign-in and same-origin Draco assets"):
            offline_scene_test(pw, "webgpu")
        with step("Offline WebGL sign-in without WebGPU and interactive orbit"):
            offline_scene_test(pw, "webgl")
        with step("Interactive local orbit on devices without either graphics backend"):
            no_gpu_scene_test(pw)
        with step("Failed scene download falls back to the local orbit"):
            no_gpu_scene_test(pw, broken_scene=True)
        with step("Chromium sign-in, dashboard, findings and navigation"):
            browser_test(pw, new)
        with step("Durable alert backlog and outage recovery"):
            live.run(
                ["exec", "-T", "api", "/app/apps/api/.venv/bin/python", "-"],
                input=(ROOT / "tests/wazuh_alert_window_smoke.py").read_text(),
            )
        with step("Offline intelligence, passive LAN and detection review"):
            live.run(
                ["exec", "-T", "api", "/app/apps/api/.venv/bin/python", "-"],
                input="SMOKE_EMAIL = " + repr(EMAIL) + "\nSMOKE_PASSWORD = " + repr(new) + "\n" +
                      (ROOT / "tests/local_security_smoke.py").read_text(),
            )
        with step("Foreground collector real local HTTP and replay"):
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                source = root / "eve.json"
                row = {"timestamp": datetime.now(UTC).isoformat(), "event_type": "dns",
                       "src_ip": "192.168.20.5", "dest_ip": "192.168.21.1",
                       "dns": {"rcode": "NXDOMAIN", "rrname": "disposable.example"}}
                source.write_text(json.dumps(row) + "\n")
                local_session = network_watch.LocalSession(8788)
                try:
                    local_session.login(EMAIL, new)
                    with network_watch.locked_state(root / "state") as checkpoint:
                        def collect():
                            return network_watch.poll(source, "suricata", passive_router.subnet("192.168.20.0/24"),
                                                      "ci-collector", "eth1", checkpoint, "disposable", local_session.send)
                        check(collect()["added"] == 1, "Collector failed to ingest")
                        check(collect() is None, "Collector repeated checkpoint")
                        checkpoint.unlink()
                        check(collect()["added"] == 0, "Collector replay duplicated data")
                finally:
                    local_session.close()
        with step("Local incident, GRC, IAM and research workflows"):
            live.run(
                ["exec", "-T", "api", "/app/apps/api/.venv/bin/python", "-"],
                input="SMOKE_EMAIL = " + repr(EMAIL) + "\nSMOKE_PASSWORD = " + repr(new) + "\n" +
                      (ROOT / "tests/local_workflows_smoke.py").read_text(),
            )
        with step("Live login throttling"):
            client = pw.request.new_context(base_url=BASE)
            try:
                # Disposable workspace, after authenticated acceptance tests.
                codes = []
                for _ in range(11):
                    response = client.post("/api/v1/auth/login", data={
                        "email": EMAIL, "password": secrets.token_hex(32),
                    })
                    codes.append(response.status)
                check(all(code in (401, 429) for code in codes), "Unexpected login response")
                check(429 in codes, "Live login throttling did not activate")
            finally:
                client.dispose()


if __name__ == "__main__":
    os.umask(0o077)
    OUT.mkdir(exist_ok=False)
    with step("Check isolated runner"):
        from playwright.sync_api import sync_playwright

        check(
            not (ROOT / ".env.aegis-live.local").exists()
            and not (ROOT / ".env.aegis-demo.local").exists(),
            "Use a clean disposable checkout",
        )
        check(not sys.flags.optimize, "Assertions must be enabled")
        subprocess.run(["docker", "compose", "version"], check=True)
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as playwright:
        suite(playwright, Path(temp))





