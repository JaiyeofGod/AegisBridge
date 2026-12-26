import hashlib
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from deploy.native import namespace_bridge, wazuh_lan, wsl, release, media, live


class NativeRemainingTests(unittest.TestCase):
    def test_agent_lane_only_private_bounded_network_and_port(self):
        self.assertEqual(wazuh_lan.config("eth1", "10.10.10.0/24", "10.10.10.10"),
                         ("10.10.10.0/24", "10.10.10.10", 24))
        rules = wazuh_lan.rules("eth1", "10.10.10.0/24", "10.10.10.10")
        self.assertEqual(rules.count("policy drop"), 3)
        self.assertIn("tcp dport 1514", rules)
        for forbidden in ("1515", "9200", "55000", "8788"):
            self.assertNotIn(forbidden, rules)
        for interface, network, ip in (("lo", "10.10.10.0/24", "10.10.10.10"),
            ("eth1;bad", "10.10.10.0/24", "10.10.10.10"),
            ("eth1", "0.0.0.0/0", "10.10.10.10"),
            ("eth1", "8.8.8.0/24", "8.8.8.8"),
            ("eth1", "10.10.10.0/24", "10.10.10.255"),
            ("eth1", "10.10.10.0/24", "10.10.11.1")):
            with self.assertRaises(ValueError):
                wazuh_lan.config(interface, network, ip)

    def test_bridge_never_accepts_arbitrary_target(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            if not hasattr(socket, "AF_UNIX"):
                with self.assertRaises(ValueError):
                    namespace_bridge.endpoints("ui-outside", root)
                return
            outer, inner = namespace_bridge.endpoints("ui-outside", root)
            self.assertEqual(outer, (socket.AF_INET, ("127.0.0.1", 8788)))
            self.assertEqual(inner[1], str(root / "ui/socket"))
            outer, inner = namespace_bridge.endpoints("agent-outside", root)
            self.assertEqual(inner, (socket.AF_INET, ("127.0.0.1", 1514)))
            with self.assertRaises(ValueError):
                namespace_bridge.endpoints("agent-inside", root, "8.8.8.8")
            with self.assertRaises(ValueError):
                namespace_bridge.endpoints("arbitrary", root)

    def test_production_acceptance_cannot_omit_a_target_or_wazuh_gate(self):
        from deploy.native import production_gate as gate, release_manifest as manifest
        record = {"schema": 1, "revision": "a" * 40, "catalog_sha512": "b" * 128,
                  "targets": {target: dict.fromkeys(gate.TARGET_GATES, True) for target in manifest.TARGETS},
                  "wazuh": dict.fromkeys(gate.WAZUH_GATES, True)}
        gate.acceptance(record, "a" * 40, "b" * 128)
        record["wazuh"]["candidate_upgrade"] = False
        with self.assertRaises(ValueError):
            gate.acceptance(record, "a" * 40, "b" * 128)
        record["wazuh"]["candidate_upgrade"] = True
        record["targets"].pop("macos-arm64")
        with self.assertRaises(ValueError):
            gate.acceptance(record, "a" * 40, "b" * 128)

    def test_wazuh_upgrade_refuses_downgrade_mixed_series_and_filebeat_change(self):
        from deploy.native.wazuh_upgrade import plan, CENTRAL
        before = dict.fromkeys(CENTRAL, "4.14.9-1")
        before["filebeat"] = "7.10.2"
        after = dict.fromkeys(CENTRAL, "4.14.12-1")
        after["filebeat"] = "7.10.2"
        self.assertEqual(plan(before, after), ["wazuh-indexer", "wazuh-manager", "wazuh-dashboard"])
        for bad in ({**after, "wazuh-indexer": "4.13.9-1"}, {**after, "filebeat": "8.0"},
                    {**after, "wazuh-dashboard": "4.14.9-1"}):
            with self.assertRaises(ValueError):
                plan(before, bad)
        with self.assertRaises(ValueError):
            plan(after, before)

    def test_wsl_live_command_is_fixed(self):
        path = Path.cwd() / "wsl.exe"
        command = wsl.live_command(path, True)
        self.assertEqual(command[-3:], ["/bin/bash", "/opt/aegisbridge/deploy/native/wsl_live.sh", "initial-account"])
        self.assertEqual(wsl.live_command(path)[-1], "restart")

    def test_integrated_package_keeps_exact_media_separate(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            src = root / "runtime.tar"
            src.write_bytes(b"fixture")
            parts = root / "parts"
            pin = media.split(src, parts, "windows/arm64", "a" * 40)
            setup = root / "setup"
            setup.mkdir()
            (setup / "aegisbridge-native-setup.exe").write_bytes(b"fixture")
            release.package(parts, pin, "windows/arm64", "a" * 40, root / "bundle.zip", root / "verified", setup)
            with zipfile.ZipFile(root / "bundle.zip") as archive:
                self.assertIn("aegisbridge-native-setup.exe", archive.namelist())
                self.assertIn("media/native-runtime.json", archive.namelist())
                self.assertIn("media/runtime-000.part", archive.namelist())
            (setup / "unexpected.exe").touch()
            with self.assertRaises(ValueError):
                release.host_files(setup, "windows/arm64")

    @unittest.skipUnless(os.name == "posix", "Guest account file permissions are POSIX")
    def test_interactive_setup_never_persists_plaintext_input(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = {"email": "fixture@example.test", "name": "Fixture",
                    "organization": "Test", "password": "synthetic-password"}
            with patch.object(live, "prompt_account", return_value=data), patch.object(
                    live, "account_command", side_effect=["empty", ""]) as call:
                live.initialize_account("python", {}, root, root, None, True)
                self.assertEqual(call.call_args.args[-1]["password"], data["password"])
                self.assertEqual(len(list(root.iterdir())), 1)
                self.assertNotIn(data["password"], next(root.iterdir()).read_text())


if __name__ == "__main__":
    unittest.main()
