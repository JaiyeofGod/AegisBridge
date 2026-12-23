"""Native preview tests use only disposable files and subprocesses."""
import hashlib
import json
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deploy.native import media, wsl
from deploy.native.supervisor import Supervisor, ServiceFailure

LINUX = sys.platform == "linux"


class NativeMediaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "guest.tar"
        self.source.write_bytes(b"native-demo-fixture" * 20)
        self.media = self.root / "media"
        self.digest = media.split(self.source, self.media, "windows/amd64", "a" * 40, 73)

    def test_roundtrip_and_no_overwrite(self):
        out = media.stage(self.media, self.digest, "windows/amd64", self.root / "stage")
        self.assertEqual(out.read_bytes(), self.source.read_bytes())
        with self.assertRaises(FileExistsError):
            media.stage(self.media, self.digest, "windows/amd64", out.parent)

    def test_wrong_target_and_catalog(self):
        for sha, target in [("b" * 128, "windows/amd64"), (self.digest, "macos/amd64")]:
            with self.assertRaises(ValueError):
                media.stage(self.media, sha, target, self.root / "stage")
        self.assertFalse((self.root / "stage").exists())

    def test_part_tamper_no_completed_artifact(self):
        part = self.media / "runtime-000.part"
        part.write_bytes(b"x" * 73)
        with self.assertRaises(ValueError):
            media.stage(self.media, self.digest, "windows/amd64", self.root / "stage")
        self.assertEqual(list((self.root / "stage").iterdir()), [])

    def test_extra_part_refused(self):
        (self.media / "extra").touch()
        with self.assertRaises(ValueError):
            media.read_catalog(self.media, self.digest, "windows/amd64")

    def test_missing_part_refused(self):
        (self.media / "runtime-000.part").unlink()
        with self.assertRaises(ValueError):
            media.read_catalog(self.media, self.digest, "windows/amd64")

    @unittest.skipUnless(LINUX, "Linux symlink fixture")
    def test_symlink_never_staged(self):
        part = self.media / "runtime-000.part"
        part.unlink()
        part.symlink_to(self.source)
        with self.assertRaises(ValueError):
            media.stage(self.media, self.digest, "windows/amd64", self.root / "stage")

    def test_catalog_path_traversal_rejected_even_if_digest_matches(self):
        path = self.media / media.CATALOG
        obj = json.loads(path.read_bytes())
        obj["artifact"] = "../bad"
        raw = json.dumps(obj).encode()
        path.write_bytes(raw)
        with self.assertRaises(ValueError):
            media.read_catalog(self.media, hashlib.sha512(raw).hexdigest(), "windows/amd64")

    def test_duplicate_catalog_keys(self):
        path = self.media / media.CATALOG
        raw = path.read_bytes().replace(b'"schema":1', b'"schema":1,"schema":1')
        path.write_bytes(raw)
        with self.assertRaises(ValueError):
            media.read_catalog(self.media, hashlib.sha512(raw).hexdigest(), "windows/amd64")


class WslTests(unittest.TestCase):
    def test_target_selection(self):
        self.assertEqual(wsl.host_target("AMD64"), "windows/amd64")
        self.assertEqual(wsl.host_target("ARM64"), "windows/arm64")
        with self.assertRaises(ValueError):
            wsl.host_target("x86")

    def test_list_utf16_and_utf8(self):
        names = "Ubuntu\r\nAegisBridge-Native-Preview\r\n"
        self.assertIn(wsl.NAME.casefold(), wsl.distro_names(names.encode("utf-16-le")))
        self.assertIn("ubuntu", wsl.distro_names(names.encode("utf-8")))

    @unittest.skipUnless(LINUX, "POSIX fake paths")
    def test_commands_are_fixed_and_no_shell(self):
        l, i = wsl.commands(Path("/wsl.exe"), Path("/new root"), Path("/guest.tar"))
        self.assertEqual(l, ["/wsl.exe", "--list", "--quiet"])
        self.assertEqual(i, ["/wsl.exe", "--import", wsl.NAME, "/new root", "/guest.tar", "--version", "2"])


@unittest.skipUnless(LINUX, "Linux service supervisor")
class LinuxNativeTests(unittest.TestCase):
    def test_supervisor_owns_and_stops_processes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with Supervisor(root) as services:
                p = services.start("sample", [sys.executable, "-c", "import time; time.sleep(60)"],
                                   {"PATH": "/usr/bin:/bin"}, root)
                services.wait_ready(lambda: True)
                self.assertIsNone(p.poll())
            self.assertIsNotNone(p.poll())

    def test_child_failure_detected_and_other_process_stopped(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(ServiceFailure), Supervisor(root) as services:
                p = services.start("first", [sys.executable, "-c", "import time; time.sleep(60)"], {}, root)
                services.start("fail", [sys.executable, "-c", "raise SystemExit(3)"], {}, root)
                services.wait_ready(lambda: False, timeout=3)
            self.assertIsNotNone(p.poll())

    def test_workspace_separate_persistent_and_private(self):
        from deploy.native.demo import workspace, environment
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "state"
            v = workspace(root)
            self.assertEqual(workspace(root), v)
            self.assertEqual((root / "native-demo.json").stat().st_mode & 0o777, 0o600)
            with patch.dict(os.environ, {"WAZUH_ENABLED": "true", "HTTPS_PROXY": "bad"}):
                base, app = environment(root, v)
            self.assertEqual(app["WAZUH_ENABLED"], "false")
            self.assertEqual(app["VULNERABILITY_SYNC_ENABLED"], "false")
            self.assertEqual(app["AEGIS_LOCAL_LIVE"], "0")
            self.assertNotIn("HTTPS_PROXY", base)
            self.assertNotIn("HTTPS_PROXY", app)
            other = Path(directory) / "different"
            other.mkdir(mode=0o700)
            (other / "old-data").touch()
            with self.assertRaises(ValueError):
                workspace(other)

    def test_native_live_separation_and_environment(self):
        from deploy.native.demo import workspace, environment, nginx_config
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "live"
            credentials = workspace(root, "live")
            self.assertNotIn("admin", credentials)
            self.assertEqual(workspace(root, "live"), credentials)
            with self.assertRaises(ValueError):
                workspace(root, "demo")
            _, app = environment(root, credentials, "live")
            self.assertEqual(app["AEGIS_LOCAL_LIVE"], "1")
            self.assertIn("@postgres:15432", app["DATABASE_URL"])
            self.assertIn("@valkey:16379", app["REDIS_URL"])
            self.assertEqual(app["S3_ENDPOINT_URL"], "http://seaweedfs:8333")
            self.assertEqual(app["CORS_ORIGINS"], "http://127.0.0.1:8788")
            self.assertNotIn("AEGIS_DEV_ADMIN_PASSWORD", app)
            self.assertEqual(app["THREAT_INTEL_SYNC_ENABLED"], "false")
            self.assertIn("listen 127.0.0.1:8788;", nginx_config(
                root, Path("/opt/live"), Path("/etc/mime"), "live"))

    def test_live_requires_actual_loopback_isolation(self):
        from deploy.native.live import require_isolation
        address = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))
        with patch("socket.if_nameindex", return_value=[(1, "lo"), (2, "eth0")]):
            with self.assertRaises(ValueError):
                require_isolation()
        with patch("socket.if_nameindex", return_value=[(1, "lo")]), patch(
                "socket.getaddrinfo", return_value=[address]):
            require_isolation(True)
        with patch("socket.if_nameindex", return_value=[(1, "lo")]), patch(
                "socket.getaddrinfo", return_value=[(*address[:4], ("10.0.0.2", 0))]):
            with self.assertRaises(ValueError):
                require_isolation()

    def test_live_private_input_and_recovery(self):
        from deploy.native.live import private_json, initialize_account
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            account = state / "account.json"
            account.write_text(json.dumps(dict(email="ci@example.test", name="CI",
                 organization="CI", password="synthetic-password")))
            account.chmod(0o644)
            with self.assertRaises(ValueError):
                private_json(account, ("email", "name", "organization", "password"))
            account.chmod(0o600)
            with patch("deploy.native.live.account_command", side_effect=["empty", ""]) as call:
                initialize_account("python", {}, state, state, account)
                keys = list(state.glob("recovery-*.txt"))
                self.assertEqual(len(keys), 1)
                self.assertEqual(keys[0].stat().st_mode & 0o777, 0o600)
                self.assertEqual(call.call_args.args[-1]["new_key"], keys[0].read_text().strip())
            with patch("deploy.native.live.account_command", return_value="ready"):
                initialize_account("python", {}, state, state, None)
                with self.assertRaises(ValueError):
                    initialize_account("python", {}, state, state, account)

    def test_port_probe_refuses_active_listener_and_allows_reuse(self):
        from deploy.native import demo
        with socket.socket() as server:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind(("127.0.0.1", 0))
            port = server.getsockname()[1]
            server.listen()
            with patch.object(demo, "PORTS", (port,)):
                with self.assertRaises(ValueError):
                    demo.available_ports()
                with socket.create_connection(("127.0.0.1", port)) as client:
                    conn, _ = server.accept()
                    # Server initiates a normal close, leaving a TCP TIME_WAIT.
                    conn.shutdown(socket.SHUT_WR)
                    client.recv(1)
                    conn.close()
        with patch.object(demo, "PORTS", (port,)):
            demo.available_ports()

    def test_nginx_uses_loopback_and_preserves_security_headers(self):
        from deploy.native.demo import nginx_config
        config = nginx_config(Path("/tmp/native"), Path("/tmp/dist"), Path("/etc/nginx/mime.types"))
        self.assertIn("listen 127.0.0.1:8787;", config)
        self.assertIn("proxy_pass http://127.0.0.1:18000;", config)
        self.assertIn("Content-Security-Policy", config)
        self.assertNotIn("api:8000", config)
        with self.assertRaises(ValueError):
            nginx_config(Path('/tmp/"bad'), Path("/tmp/dist"), Path("/etc/nginx/mime.types"))


if __name__ == "__main__":
    unittest.main()
