import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deploy.local import monitor_service, network_watch, openwrt_fetch, openwrt_watch, passive_router, wheelhouse


class MonitorTests(unittest.TestCase):
    def test_openwrt_scope_and_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "leases.json"
            source.write_text(json.dumps({"dhcp_leases": [
                {"ipaddr":"192.168.1.10","expires":120,"hostname":"private","macaddr":"private"},
                {"ipaddr":"192.168.2.20","expires":120},
                {"ipaddr":"192.168.1.30","expires":0},
                {"ipaddr":"192.168.1.10","expires":False}]}))
            calls = []
            with network_watch.locked_state(root / "state") as path:
                args = (source, passive_router.subnet("192.168.1.0/24"), "router", "lan", path, "binding")
                def fail(body):
                    raise RuntimeError()
                with self.assertRaises(RuntimeError):
                    openwrt_watch.poll(*args, fail)
                self.assertFalse(path.exists())
                openwrt_watch.poll(*args, calls.append)
                openwrt_watch.poll(*args, calls.append)
                self.assertEqual(len(calls), 1)
                rows = json.loads(calls[0]["content"])
                self.assertEqual([r["ip"] for r in rows], ["192.168.1.10"])
                self.assertEqual(set(rows[0]), {"ip", "state", "timestamp"})
                with self.assertRaises(ValueError):
                    network_watch.load_state(path, "wrong")

    def test_credential_permissions(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"CREDENTIALS_DIRECTORY":tmp}):
            path = Path(tmp)/"local-account"
            path.write_text('{"email":"fixture@example.test","password":"never-logged"}')
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                monitor_service.credentials()
            path.chmod(0o600)
            self.assertEqual(monitor_service.credentials()["email"], "fixture@example.test")

    def test_wheel_media_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wheel = root / "demo_pkg-1.0-1-py3-none-any.whl"
            wheel.write_bytes(b"disposable fake wheel")
            raw = wheelhouse.lock(root)
            (root/"requirements.lock").write_bytes(raw)
            digest = hashlib.sha256(raw).hexdigest()
            wheelhouse.verify(root, digest)
            wheel.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                wheelhouse.verify(root, digest)

    def test_router_command_is_fixed_and_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("key", "hosts"):
                (root/name).write_text("fixture")
            config = {"address":"192.168.1.1","user":"reader","identity":str(root/"key"),"known_hosts":str(root/"hosts")}
            net = passive_router.subnet("192.168.1.0/24")
            cmd = openwrt_fetch.command(config, net)
            self.assertEqual(cmd[-4:], ["ubus","call","luci-rpc","getDHCPLeases"])
            self.assertIn("StrictHostKeyChecking=yes",cmd)
            with self.assertRaises(ValueError):
                openwrt_fetch.command(dict(config,address="192.168.2.1"), net)
            with self.assertRaises(ValueError):
                openwrt_fetch.command(dict(config,user="reader;sh"), net)
