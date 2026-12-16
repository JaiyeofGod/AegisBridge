"""Test same-host Linux enrollment without installing or starting a real agent."""
import base64
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from deploy.local import agent

CONFIG = "<ossec_config><client><server><address>MANAGER_IP</address><port>1514</port><protocol>tcp</protocol></server></client></ossec_config>"
RAW = "001 fresh any " + "a" * 64
KEY = base64.b64encode(RAW.encode()).decode()


@unittest.skipUnless(os.name == "posix", "Linux enrollment uses POSIX file permissions")
class EndpointEnrollmentTests(unittest.TestCase):
    def test_config_refuses_existing_remote_and_multiple_servers(self):
        self.assertIn("127.0.0.1", agent.local_agent_config(CONFIG))
        self.assertIn("192.168.56.10", agent.local_agent_config(CONFIG, "192.168.56.10"))
        with self.assertRaises(ValueError):
            agent.local_agent_config(CONFIG, "8.8.8.8")
        for bad in (CONFIG.replace("MANAGER_IP", "remote.example"),
                    CONFIG.replace("1514", "1515"),
                    CONFIG.replace("</client>", "<server/></client>")):
            with self.assertRaises(ValueError):
                agent.local_agent_config(bad)

    def test_private_key_import_never_appears_in_arguments(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "etc").mkdir()
            config = root / "etc/ossec.conf"
            config.write_text(CONFIG)
            config.chmod(0o640)
            keys = root / "etc/client.keys"
            keys.touch()
            key = root / "new.key"
            key.write_text(KEY + "\n")
            key.chmod(0o600)
            def run(args, **kwargs):
                if args[:2] == ["systemctl", "is-active"]:
                    return SimpleNamespace(returncode=3, stdout="inactive\n")
                if args[0].endswith("manage_agents"):
                    self.assertIn(KEY, kwargs["input"])
                    self.assertNotIn(KEY, repr(args))
                    self.assertTrue(kwargs["capture_output"])
                    keys.write_text(RAW + "\n")
                return SimpleNamespace(returncode=0)
            with patch.object(agent, "elevated", return_value=True), \
                 patch.object(agent, "require_pinned_linux_agent"), \
                 patch.object(agent.subprocess, "run", side_effect=run) as command:
                with self.assertRaises(ValueError):
                    agent.enroll_linux(key, "Linux", False, root)
                command.assert_not_called()
                agent.enroll_linux(key, "Linux", True, root)
                self.assertIn("127.0.0.1", config.read_text())
                self.assertEqual(config.stat().st_mode & 0o777, 0o640)
                self.assertEqual((root / "etc/ossec.conf.aegis-enrollment.bak").read_text(), CONFIG)
                self.assertEqual(command.call_args.args[0], ["systemctl", "enable", "--now", "wazuh-agent"])
                with self.assertRaisesRegex(ValueError, "Existing agent identity"):
                    agent.enroll_linux(key, "Linux", True, root)

    def test_reject_public_and_symlinked_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "key"
            path.write_text(KEY)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                agent.read_local_key(path)
            path.chmod(0o600)
            link = Path(temp) / "link"
            link.symlink_to(path)
            with self.assertRaises(OSError):
                agent.read_local_key(link)
