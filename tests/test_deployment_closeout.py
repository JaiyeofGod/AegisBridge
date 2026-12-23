"""Local-only integration tooling regression, no network access and no customer data."""
from datetime import UTC, datetime
import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock

from deploy.local import assurance_review, offline_scan, passive_router, runtime_media, sigma_review

ROOT = Path(__file__).resolve().parents[1]


def pure(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "apps/api/app/services" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


class CloseoutTests(unittest.TestCase):
    def test_network_export_redaction_summary_inputs(self):
        now = datetime.now(UTC)
        net = passive_router.subnet("192.168.9.0/24")
        line = "0 aa:bb:cc:dd:ee:ff 192.168.9.5 private-host private-client"
        rows = passive_router.leases(line + "\n0 aa:bb:cc:dd:ee:ff 192.168.8.5 private-host private-client", net, now)
        self.assertEqual(len(rows), 1)
        self.assertNotIn("private", json.dumps(rows))
        network = pure("local_network")
        result, skipped = network.parse("dhcp", "router", "lan", str(net), json.dumps(rows), now)
        self.assertEqual((result[0]["kind"], skipped), ("dhcp", 0))
        evt = {"timestamp":now.isoformat(), "event_type":"dns", "src_ip":"192.168.9.5", "dest_ip":"8.8.8.8",
               "proto":"UDP", "dns":{"rcode":"NXDOMAIN","rrname":"private.test"},"payload":"secret"}
        clean = passive_router.eve(json.dumps(evt), net)[0]
        self.assertNotIn("private.test", json.dumps(clean))
        self.assertNotIn("8.8.8.8", json.dumps(clean))
        parsed, _ = network.parse("suricata","router","lan",str(net),json.dumps(clean),now)
        self.assertEqual(parsed[0]["rule_id"], "NXDOMAIN")
        with self.assertRaises(ValueError):
            passive_router.subnet("8.8.8.0/24")

    def test_framework_and_sigma_report_constraints(self):
        catalog = pure("local_catalog")
        raw = json.dumps([{"code":"CI-1","title":"Synthetic control","family":None}])
        self.assertEqual(catalog.framework_rows(raw,sha(raw.encode()))[0]["code"],"CI-1")
        with self.assertRaises(ValueError):
            catalog.framework_rows(raw,"0"*64)
        repeated = raw[:-1] + "," + raw[1:]
        with self.assertRaises(ValueError):
            catalog.framework_rows(repeated,sha(repeated.encode()))
        report = {"format":"sigma-review-v1","rules_sha256":"1"*64,"events_sha256":"2"*64,
                  "engine_version":"1.5.1","event_count":1,"rules":[{"id":"00000000-0000-4000-8000-000000000001","matches":0}]}
        raw = json.dumps(report)
        self.assertEqual(catalog.sigma_report(raw,sha(raw.encode())),report)
        report["rules"][0]["raw"] = "not allowed"
        raw = json.dumps(report)
        with self.assertRaises(ValueError):
            catalog.sigma_report(raw,sha(raw.encode()))

    def test_sigma_adapter_rejects_unknown_rule_and_preserves_counts(self):
        rule = SimpleNamespace(id="00000000-0000-4000-8000-000000000001")
        coll = Mock()
        coll.from_yaml.return_value = SimpleNamespace(rules=[rule])
        instance = Mock()
        instance.errors = []
        instance.match.return_value = [SimpleNamespace(rule=rule)]
        context = Mock()
        context.__enter__ = Mock(return_value=instance)
        context.__exit__ = Mock(return_value=False)
        matcher = Mock(return_value=context)
        evt = json.dumps([{"timestamp":"2026-01-01T00:00:00Z","logsource":{"product":"windows"},"data":{"sensitive":"private"}}])
        result = sigma_review.evaluate("synthetic rules",evt,collection_cls=coll,event_cls=Mock(),source_cls=Mock(),matcher_cls=matcher)
        self.assertEqual(result["rules"][0]["matches"],1)
        self.assertNotIn("private",json.dumps(result))
        instance.errors = ["failure"]
        with self.assertRaises(ValueError):
            sigma_review.evaluate("synthetic rules",evt,collection_cls=coll,event_cls=Mock(),source_cls=Mock(),matcher_cls=matcher)

    def test_image_sbom_and_remediation_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "db"
            db.mkdir()
            (db/"trivy.db").write_bytes(b"db")
            (db/"metadata.json").write_bytes(b"meta")
            archive = root/"image.tar"
            archive.write_bytes(b"fixture")
            image = "sha256:"+"a"*64
            docker = Mock()
            report = {"bomFormat":"CycloneDX","specVersion":"1.6","components":[{"name":"example"}]}
            docker.run.side_effect=[json.dumps([{"Id":image}]),json.dumps(report)]
            output=root/"sbom.json"
            with self.assertRaises(ValueError):
                offline_scan.scan(docker,image,archive,db,sha(b"db"),sha(b"meta"),output,"image",report_format="cyclonedx")
            self.assertEqual(offline_scan.scan(docker,image,archive,db,sha(b"db"),sha(b"meta"),output,"image",
                                               report_format="cyclonedx",source_hash=sha(b"fixture"))[1],1)
            finding = "a"*24
            old = root/"report.json"
            raw = json.dumps({"format":1,"findings":[{"id":finding,"observation":"observed","disposition":"open","note":""}]}).encode()
            old.write_bytes(raw)
            with self.assertRaises(ValueError):
                assurance_review.review(old,sha(raw),root/"review.json",finding,"remediated","Still observed")
            assurance_review.review(old,sha(raw),root/"review.json",finding,"in_review","Inspect fixture")
            self.assertEqual(old.read_bytes(),raw)
            self.assertEqual(json.loads((root/"review.json").read_bytes())["findings"][0]["disposition"],"in_review")

    def test_runtime_media_digest_and_copy_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root/"source"
            src.mkdir()
            name = "Docker Desktop Installer.exe"
            (src/name).write_bytes(b"fixture")
            (src/"private.txt").write_text("not a release file")
            raw = json.dumps({"format":1,"platform":"windows/amd64","files":{name:hashlib.sha512(b"fixture").hexdigest()}}).encode()
            catalog=root/"catalog.json"
            catalog.write_bytes(raw)
            digest=hashlib.sha512(raw).hexdigest()
            out=root/"kit"
            runtime_media.assemble(src,catalog,digest,out,"windows/amd64")
            self.assertEqual(set(p.name for p in out.iterdir()),{"runtime.json",name})
            (src/name).write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                runtime_media.assemble(src,catalog,digest,root/"invalid","windows/amd64")
            self.assertFalse((root/"invalid").exists())
