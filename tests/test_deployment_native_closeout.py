import hashlib
import io
import json
import os
from pathlib import Path
import socket
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from deploy.native import reader_media, namespace_bridge, wazuh_lan, wsl, wazuh_vendor_build, release_manifest, wazuh_reader


class NativeCloseoutTests(unittest.TestCase):
    def test_only_one_private_indexer_target(self):
        for ip in ("127.0.0.1", "10.10.10.10", "192.168.0.8", "172.16.0.2"):
            self.assertEqual(reader_media.address(ip), ip)
        for ip in ("8.8.8.8", "127.0.0.2", "localhost", "169.254.1.2", "https://10.0.0.1", "::1"):
            with self.assertRaises(ValueError):
                reader_media.address(ip)
        command = wsl.live_command(Path.cwd() / "wsl.exe", reader_address="10.10.10.10")
        self.assertEqual(command[-2:], ["reader", "10.10.10.10"])
        with self.assertRaises(ValueError):
            wsl.live_command(Path.cwd() / "wsl.exe", True, "10.10.10.10")
        if hasattr(socket, "AF_UNIX"):
            root = Path.cwd().resolve()
            self.assertEqual(namespace_bridge.endpoints("indexer-outside", root, "10.10.10.10")[1],
                             (socket.AF_INET, ("10.10.10.10", 9200)))
            self.assertEqual(namespace_bridge.endpoints("indexer-inside", root)[0],
                             (socket.AF_INET, ("127.0.0.1", 9200)))

    def test_lan_indexer_closed_by_default_and_single_client_when_enabled(self):
        default = wazuh_lan.rules("eth1", "10.10.10.0/24", "10.10.10.10")
        self.assertNotIn("9200", default)
        approved = wazuh_lan.rules("eth1", "10.10.10.0/24", "10.10.10.10", "10.10.10.20")
        self.assertIn("ip saddr 10.10.10.20 ip daddr 10.10.10.10 tcp dport 9200", approved)
        with self.assertRaises(ValueError):
            wazuh_lan.rules("eth1", "10.10.10.0/24", "10.10.10.10", "10.10.11.20")

    def test_envelope_rejects_admin_bad_ca_and_wrong_length(self):
        data = {"username": "admin", "password": "fixture-password-123", "ca_sha256": "0" * 64,
                "indexer_host": "wazuh.indexer"}
        with self.assertRaises(ValueError):
            reader_media.encode(data, b"not-a-certificate")
        data["username"] = "aegis_native_" + "a" * 24
        with self.assertRaises(ValueError):
            reader_media.encode(data, b"not-a-certificate")
        with self.assertRaises(ValueError):
            reader_media.decode(b"{}")

    def test_reader_must_be_denied_admin_api_and_all_three_indexes(self):
        name = "aegis_native_" + "a" * 24
        reader = {"username": name, "password": "synthetic-only"}
        responses = [(200, {"user_name": name, "roles": [name]}), (403, {}), (200, {}), (200, {}), (200, {})]
        with patch.object(wazuh_reader, "request", side_effect=responses) as req:
            wazuh_reader.verify_reader(None, reader)
            self.assertEqual(req.call_count, 5)
        responses[1] = (200, {})
        with patch.object(wazuh_reader, "request", side_effect=responses):
            with self.assertRaises(ValueError):
                wazuh_reader.verify_reader(None, reader)

    def test_independent_vendor_member_manifest_rejects_tampered_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = root / "members.json"
            content = b"public fixture"
            manifest.write_text(json.dumps({"wazuh-offline/fixture.deb": hashlib.sha512(content).hexdigest()}))
            pin = hashlib.sha512(manifest.read_bytes()).hexdigest()
            def archive(path, data):
                with tarfile.open(path, "w:gz") as tar:
                    item = tarfile.TarInfo("wazuh-offline/fixture.deb")
                    item.size = len(data)
                    tar.addfile(item, io.BytesIO(data))
            archive(root / "ok.tar.gz", content)
            wazuh_vendor_build.verified_members(root / "ok.tar.gz", manifest, pin)
            archive(root / "bad.tar.gz", b"tampered")
            with self.assertRaises(ValueError):
                wazuh_vendor_build.verified_members(root / "bad.tar.gz", manifest, pin)

    def test_production_catalog_requires_both_vendor_assets(self):
        self.assertTrue({"wazuh-linux-amd64.zip", "wazuh-linux-arm64.zip"} <= release_manifest.PRODUCTION_ASSETS)
        self.assertFalse(release_manifest.VENDOR_ZIPS & release_manifest.ASSETS)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in release_manifest.ASSETS:
                (root / name).write_bytes(b"fixture")
            with self.assertRaises(ValueError):
                release_manifest.catalog(root, "a" * 40, "production")


if __name__ == "__main__":
    unittest.main()
