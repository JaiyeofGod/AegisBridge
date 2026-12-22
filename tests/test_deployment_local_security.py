"""Pure passive collection and review-rule regression; no device traffic."""
from datetime import UTC, datetime
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from deploy.local import passive_neighbors

ROOT = Path(__file__).resolve().parents[1]


def pure(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / ("apps/api/app/services/" + name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


network = pure("local_network")
detect = pure("local_detections")


class LocalSecurityTests(unittest.TestCase):
    def test_neighbor_cache_only(self):
        run = Mock(return_value=SimpleNamespace(stdout=json.dumps([
            {"dst": "192.168.20.7", "dev": "eth1", "state": ["STALE"], "lladdr": "private"},
            {"dst": "192.168.21.8", "dev": "eth1", "state": ["REACHABLE"]},
            {"dst": "192.168.20.9", "dev": "eth1", "state": ["FAILED"]},
        ])))
        result = passive_neighbors.collect("eth1", "192.168.20.0/24", run=run)
        self.assertEqual(result[0]["ip"], "192.168.20.7")
        self.assertEqual(len(result), 1)
        self.assertNotIn("lladdr", result[0])
        self.assertEqual(run.call_args.args[0], ["ip", "-j", "neigh", "show", "dev", "eth1"])
        with self.assertRaises(ValueError):
            passive_neighbors.collect("eth1", "8.8.8.0/24", run=run)
        self.assertEqual(run.call_count, 1)

    def test_sensor_scope_redaction_dedup_and_no_content(self):
        now = datetime.now(UTC)
        event = {"timestamp": now.isoformat(), "event_type": "alert", "src_ip": "192.168.20.2",
                 "dest_ip": "192.168.22.3", "proto": "UDP", "alert": {"signature_id": 123, "severity": 2},
                 "flow_id": 992, "payload": "do-not-store", "dns": {"rrname": "private.example"}}
        rows, skipped = network.parse("suricata", "sensor1", "eth1", "192.168.20.0/24",
                                      "\n".join(json.dumps(x) for x in [event, event, dict(event, src_ip="192.168.22.4")]), now)
        self.assertEqual((len(rows), skipped), (1, 1))
        self.assertIsNone(rows[0]["peer_address"])
        self.assertNotIn("payload", rows[0])
        self.assertNotIn("dns", rows[0])
        self.assertNotIn("flow_id", rows[0])
        with self.assertRaises(ValueError):
            network.parse("neighbors", "sensor1", "eth1", "192.168.20.0/24",
                          json.dumps([{"state": "REACHABLE", "ip": "192.168.21.1", "timestamp": now.isoformat()}]), now)

    def test_rule_pack(self):
        result = detect.validation()
        self.assertEqual(result["rule_count"], 12)
        self.assertEqual(result["case_count"], 36)
        self.assertEqual(result["passed_count"], result["case_count"])
        self.assertEqual(detect.classify({"source": "wazuh", "attack_technique": ["T1110.001"]}), ["auth-password"])
        self.assertEqual(detect.classify({"source": "suricata", "kind": "flow", "rule_level": 1}), [])


if __name__ == "__main__":
    unittest.main()
