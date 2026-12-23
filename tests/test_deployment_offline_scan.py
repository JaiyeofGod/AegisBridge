import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from deploy.local.offline_scan import scan, scan_command


class OfflineScannerTests(unittest.TestCase):
    def test_pinned_networkless_command(self):
        cmd = scan_command("sha256:" + "a" * 64, Path("/private/input"), Path("/private/cache"), "image")
        for arg in ("--pull=never", "--network=none", "--read-only", "--cap-drop=ALL",
                    "--offline-scan", "--skip-db-update", "--skip-java-db-update", "--skip-check-update"):
            self.assertIn(arg, cmd)
        self.assertIn("type=bind,src=/private/input,dst=/input,readonly", cmd)
        self.assertIn("HOME=/tmp", cmd)
        if sys.platform.startswith("linux"):
            self.assertEqual(cmd[cmd.index("--user")+1], f"{os.getuid()}:{os.getgid()}")
        with self.assertRaises(ValueError):
            scan_command("latest", Path("/private/input"), Path("/private/cache"), "fs")

    def test_report_and_database_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "db"
            db.mkdir()
            data, meta = b"fixture-db", b"{}"
            (db / "trivy.db").write_bytes(data)
            (db / "metadata.json").write_bytes(meta)
            src = root / "source"
            src.mkdir()
            image = "sha256:" + "a" * 64
            docker = Mock()
            docker.run.side_effect = [json.dumps([{"Id": image}]), json.dumps({"SchemaVersion": 2, "Results": [
                {"Vulnerabilities": [{"VulnerabilityID": "CVE-2025-1234", "PkgName": "example", "InstalledVersion": "1.0", "Severity": "HIGH"}]}]})]
            h = lambda v: hashlib.sha256(v).hexdigest()
            out = root / "result.json"
            with self.assertRaises(ValueError):
                scan(docker, image, src, db, "0" * 64, h(meta), out, "fs")
            docker.run.assert_not_called()
            digest, count = scan(docker, image, src, db, h(data), h(meta), out, "fs")
            self.assertEqual((digest, count), (h(out.read_bytes()), 1))
            self.assertEqual(docker.run.call_count, 2)
            with self.assertRaises(ValueError):
                scan(docker, image, src, db, h(data), h(meta), out, "fs")


    def test_malformed_scanner_result_never_creates_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db, src = root / "db", root / "source"
            db.mkdir()
            src.mkdir()
            data, meta = b"fixture-db", b"{}"
            (db / "trivy.db").write_bytes(data)
            (db / "metadata.json").write_bytes(meta)
            image = "sha256:" + "a" * 64
            digest = lambda value: hashlib.sha256(value).hexdigest()
            for result in ("", "{}",
                           json.dumps({"SchemaVersion": 2, "Results": []})):
                with self.subTest(result=result):
                    docker = Mock()
                    docker.run.side_effect = [json.dumps([{"Id": image}]), result]
                    output = root / "result.json"
                    with self.assertRaises(ValueError):
                        scan(docker, image, src, db, digest(data), digest(meta), output, "fs")
                    self.assertFalse(output.exists())
