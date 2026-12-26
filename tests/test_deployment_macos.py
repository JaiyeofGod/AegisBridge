"""Disposable macOS enrollment tests; no actual service or package changes."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from deploy.local import agent
from test_deployment_endpoint_enrollment import CONFIG, KEY, RAW


class MacEnrollmentTests(unittest.TestCase):
    def test_verified_local_enrollment(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "etc").mkdir()
            config = root / "etc/ossec.conf"
            config.write_text(CONFIG)
            config.chmod(0o640)
            keys = root / "etc/client.keys"
            keys.touch()
            key = root / "private.key"
            key.write_text(KEY)
            key.chmod(0o600)

            def run(args, **kwargs):
                if args[-1] == "info":
                    return SimpleNamespace(stdout='WAZUH_VERSION="v4.14.12"\nWAZUH_TYPE="agent"\n')
                if args[-1] == "status":
                    return SimpleNamespace(stdout="wazuh-agentd not running...\n")
                if "print" in args:
                    return SimpleNamespace(returncode=113)
                if args[0].endswith("manage_agents"):
                    self.assertIn(KEY, kwargs["input"])
                    self.assertNotIn(KEY, str(args))
                    keys.write_text(RAW)
                return SimpleNamespace(returncode=0)

            with patch.object(agent, "elevated", return_value=True), patch.object(agent.subprocess, "run", side_effect=run) as cmd:
                with self.assertRaises(ValueError):
                    agent.enroll_posix(key, "Darwin", False, root)
                cmd.assert_not_called()
                agent.enroll_posix(key, "Darwin", True, root)
                self.assertEqual(cmd.call_args.args[0], ["/bin/launchctl", "bootstrap", "system", "/Library/LaunchDaemons/com.wazuh.agent.plist"])
                self.assertIn("127.0.0.1", config.read_text())
                self.assertEqual(config.stat().st_mode & 0o777, 0o640)
                with self.assertRaisesRegex(ValueError, "Existing agent identity"):
                    agent.enroll_posix(key, "Darwin", True, root)

    def test_only_direct_private_mac_adapter_without_gateway(self):
        def run(args, **kwargs):
            if args[0] == "/sbin/route":
                return SimpleNamespace(stdout="interface: en1\nflags: <UP,HOST,DONE>\n")
            if args[0] == "/sbin/ifconfig":
                return SimpleNamespace(stdout="en1: flags=8863<UP,BROADCAST,RUNNING>\n inet 192.168.56.11 netmask 0xffffff00\n")
            return SimpleNamespace(stdout=routes)
        routes = "default 192.168.1.1 UGSc en0\n"
        with patch.object(agent.subprocess, "run", side_effect=run):
            agent.verify_macos_endpoint("192.168.56.10", "192.168.56.11")
            with self.assertRaises(ValueError):
                agent.verify_macos_endpoint("192.168.57.10", "192.168.56.11")
            routes = "default 192.168.56.1 UGSc en1\n"
            with self.assertRaisesRegex(ValueError, "default route"):
                agent.verify_macos_endpoint("192.168.56.10", "192.168.56.11")
