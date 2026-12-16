"""Disposable tests for opt-in Wazuh provisioning (no Docker or network)."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import start
from deploy.local import wazuh

UPSTREAM_COMPOSE = """services:
  wazuh.manager:
    restart: always
    ports:
      - "1514:1514"
      - "1515:1515"
      - "514:514/udp"
      - "55000:55000"
    environment:
      - INDEXER_PASSWORD=SecretPassword
      - API_PASSWORD=MyS3cr37P450r.*-
  wazuh.indexer:
    restart: always
    ports:
      - "9200:9200"
  wazuh.dashboard:
    restart: always
    ports:
      - 443:5601
    environment:
      - INDEXER_PASSWORD=SecretPassword
      - API_PASSWORD=MyS3cr37P450r.*-
      - DASHBOARD_PASSWORD=kibanaserver
"""

class ManagedWazuhTests(unittest.TestCase):
    def test_resource_checks_fail_closed(self):
        valid = {"OSType": "linux", "Architecture": "x86_64", "NCPU": 4, "MemTotal": 8 * 1024**3}
        wazuh.preflight(valid, 50 * 1024**3)
        for bad in ({"NCPU": 3}, {"MemTotal": 7 * 1024**3}, {"OSType": "windows"}, {"Architecture": "386"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                wazuh.preflight(dict(valid, **bad), 50 * 1024**3)
        with self.assertRaises(ValueError):
            wazuh.preflight(valid, 49 * 1024**3)

    def test_compose_hardening_and_upstream_drift(self):
        creds = {name: "fake-" + name for name in ("admin", "dashboard", "api", "reader")}
        output = wazuh.hardened_compose(UPSTREAM_COMPOSE, creds)
        for forbidden in ("SecretPassword", "MyS3cr37P450r.*-", "DASHBOARD_PASSWORD=kibanaserver",
                          '"1515:1515"', '"55000:55000"', '"9200:9200"', "restart: always"):
            self.assertNotIn(forbidden, output)
        self.assertIn('"127.0.0.1:1514:1514"', output)
        self.assertIn('"127.0.0.1:8443:5601"', output)
        self.assertIn("networks: [default, aegis_link]", output)
        with self.assertRaises(ValueError):
            wazuh.hardened_compose(UPSTREAM_COMPOSE.replace("443:5601", "443:443"), creds)
        users = wazuh.users(creds, lambda value: "hash-" + value)
        self.assertEqual(set(users), {"_meta", "admin", "kibanaserver", "readall"})
        self.assertEqual(users["readall"]["backend_roles"], ["readall"])

    def test_connection_preserves_secrets_and_refuses_existing_integrations(self):
        original = "LIVE_DB=local-test\nLIVE_SESSION=local-session\nLIVE_WAZUH=false\nLIVE_INDEXER=\n"
        values = wazuh.connection_values({"reader": "disposable-reader"})
        result = wazuh.connected_env(original, values)
        self.assertIn("LIVE_DB=local-test\nLIVE_SESSION=local-session\n", result)
        self.assertIn("LIVE_INDEXER=https://wazuh.indexer:9200", result)
        self.assertEqual(wazuh.connected_env(result, values), result)
        for bad in (original.replace("false", "true"), original.replace("LIVE_INDEXER=", "LIVE_INDEXER=https://external.test"),
                    original + "LIVE_MANAGER_USER=existing\n", original + "LIVE_DB=duplicate\n"):
            with self.assertRaises(ValueError):
                wazuh.connected_env(bad, values)

    def test_remote_docker_is_rejected(self):
        with patch.dict("os.environ", {"DOCKER_HOST": "ssh://remote.test"}):
            with self.assertRaises(ValueError):
                wazuh.check_local_docker()

    def test_managed_launcher_uses_internal_network_and_overlay(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(start, "LIVE", Path(tmp) / "live"), \
                patch.object(start.sys, "argv", ["start.py", "check-wazuh", "--mode", "live"]), \
                patch.object(start.subprocess, "run", return_value=SimpleNamespace(stdout="")) as run:
            start.initialize(start.LIVE)
            original = start.LIVE.read_text()
            start.LIVE.write_text(wazuh.connected_env(original, wazuh.connection_values({"reader": "test-only"})))
            start.main()
            self.assertTrue(any(str(v).endswith("managed-wazuh.yaml") for v in run.call_args.args[0]))
            self.assertEqual(run.call_args.kwargs["env"]["LIVE_INTERNAL"], "true")

if __name__ == "__main__":
    unittest.main()
