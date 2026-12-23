import json
import tempfile
import unittest
from pathlib import Path

from deploy.local import assurance as a


class AssuranceTests(unittest.TestCase):
    def test_pnpm_inventory_and_unsupported_format(self):
        raw = b"lockfileVersion: '9.0'\npackages:\n  '@scope/name@1.2.3':\n    resolution: {}\n  plain@2.0.0:\n    resolution: {}\nsnapshots:\n"
        self.assertEqual(a.node_packages(raw), {("@scope/name", "1.2.3"), ("plain", "2.0.0")})
        with self.assertRaises(ValueError):
            a.node_packages(raw.replace(b"9.0", b"8.0"))
        with self.assertRaises(ValueError):
            a.node_packages(raw.replace(b"plain@2.0.0", b"plain@file:tmp"))

    def test_secret_redaction_and_static_review(self):
        fake = "gh" + "p_" + "a" * 36
        text = "value = " + repr(fake) + "\nsubprocess.run('cmd', shell=True)\n"
        findings = a.scan_text("deploy/local/fixture.py", text)
        self.assertEqual({x["kind"] for x in findings}, {"secret-pattern", "static-review"})
        self.assertNotIn(fake, a.canonical(findings).decode())
        self.assertEqual(findings[0]["line"], 1)

    def test_digest_bound_import_and_disposition(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            data = {"SchemaVersion": 2, "Results": [{"Target": "private/path",
                "Vulnerabilities": [{"VulnerabilityID": "CVE-2026-12345", "PkgName": "example",
                  "InstalledVersion": "1.0.0", "Severity": "HIGH", "Description": "private content"}]}]}
            raw = json.dumps(data).encode()
            path.write_bytes(raw)
            rows, _ = a.read_scan(path, a.sha(raw), "synthetic")
            self.assertNotIn("private", json.dumps(rows))
            report = {"format": 1, "findings": a.reconcile(rows)}
            report["findings"][0].update(disposition="in_review", note="Synthetic review")
            self.assertEqual(a.reconcile(rows, report)[0]["disposition"], "in_review")
            self.assertEqual(a.reconcile([], report)[0]["observation"], "not_observed")
            with self.assertRaises(ValueError):
                a.read_scan(path, "0" * 64, "synthetic")

    def test_repository_sbom_when_lockfiles_present(self):
        root = Path(__file__).resolve().parents[1]
        if not (root / "pnpm-lock.yaml").exists() or not (root / "apps/api/uv.lock").exists():
            self.skipTest("Partial launcher fixture checkout")
        first, second = a.sbom(root), a.sbom(root)
        self.assertEqual(a.canonical(first), a.canonical(second))
        refs = [item["bom-ref"] for item in first["components"]]
        self.assertEqual(len(refs), len(set(refs)))
        self.assertTrue(any(r.startswith("pkg:pypi/") for r in refs))
        self.assertTrue(any(r.startswith("pkg:npm/") for r in refs))
        self.assertTrue(any(r.startswith("image:wazuh/") for r in refs))


if __name__ == "__main__":
    unittest.main()
