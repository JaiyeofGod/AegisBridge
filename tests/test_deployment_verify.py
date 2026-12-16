"""Fast smoke-check regression tests without Docker or network access."""

import io
import json
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from deploy.local.verify import post_deploy, verify


def responses(mode):
    return {
        "/signin": (
            200,
            '<div id="root"></div><script type="module" src="/assets/app.js"></script>',
        ),
        "/assets": (
            200,
            '<div id="root"></div><script type="module" src="/assets/app.js"></script>',
        ),
        "/assets/app.js": (200, "var x = 1;" * 20),
        "/api/v1/health/live": (200, {"status": "ok"}),
        "/api/v1/health/ready": (
            200,
            {
                "status": "ready",
                "checks": [
                    {"name": name, "status": "ok"}
                    for name in ["postgresql", "redis", "object_storage"]
                ],
            },
        ),
        "/api/v1/auth/session": (200, {"authenticated": False}),
        "/api/v1/auth/me": (401, {}),
        "/api/v1/assets": (401, {}),
        "/api/v1/local/status": (401 if mode == "live" else 404, {}),
    }


class Fake:
    def __init__(self, mode):
        self.routes = responses(mode)
        self.port = 8788 if mode == "live" else 8787

    def open(self, url, timeout):
        dest = urlsplit(url)
        if dest.hostname != "127.0.0.1" or dest.port != self.port:
            raise AssertionError("Unexpected destination")
        status, value = self.routes[dest.path]
        body = io.BytesIO(
            (value if isinstance(value, str) else json.dumps(value)).encode()
        )
        body.status = status
        return body


class Checks(unittest.TestCase):
    def test_modes(self):
        for mode in ("live", "demo"):
            verify(mode, Fake(mode))

    def test_failures(self):
        for path, value in [
            ("/api/v1/assets", (200, {})),
            ("/assets/app.js", (200, "<html>" * 25)),
            ("/api/v1/health/ready", (200, {"status": "ready", "checks": []})),
            ("/api/v1/local/status", (404, {})),
        ]:
            with self.subTest(path=path):
                fake = Fake("live")
                fake.routes[path] = value
                with self.assertRaises(ValueError):
                    verify("live", fake)

    def test_asset_route_regression(self):
        for mode in ("live", "demo"):
            for value in (
                (301, ""),
                (403, "Forbidden"),
                (200, "<html>Index of /assets/</html>"),
                (200, '<div id="root"></div>'),
            ):
                with self.subTest(mode=mode, status=value[0]):
                    fake = Fake(mode)
                    fake.routes["/assets"] = value
                    with self.assertRaisesRegex(ValueError, "/assets|Asset inventory"):
                        verify(mode, fake)

    def test_services_and_database(self):
        services = "postgres valkey seaweedfs worker api web"
        run = Mock(return_value=SimpleNamespace(stdout=services))
        with self.assertRaisesRegex(SystemExit, "scheduler"):
            post_deploy("live", run)
        run.side_effect = [
            SimpleNamespace(stdout=services),
            subprocess.CalledProcessError(1, ["alembic"]),
        ]
        with self.assertRaisesRegex(SystemExit, "migration"):
            post_deploy("demo", run)
        run = Mock(return_value=SimpleNamespace(stdout=services))
        with patch("deploy.local.verify.verify") as probe:
            post_deploy("demo", run)
            probe.assert_called_once_with("demo")
        self.assertEqual(run.call_args.args[0][-2:], ["current", "--check-heads"])
