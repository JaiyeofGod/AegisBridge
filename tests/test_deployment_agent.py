"""Test package selection and fail-closed installation without installing agents."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deploy.local import agent


class AgentInstallTests(unittest.TestCase):
    def test_platform_selection(self):
        self.assertEqual(agent.package_names("Darwin", "arm64"), ["wazuh-agent-4.14.12-1.arm64.pkg"])
        self.assertEqual(agent.package_names("Windows", "AMD64"), ["wazuh-agent-4.14.12-1.msi"])
        self.assertIn("wazuh-agent_4.14.12-1_amd64.deb", agent.package_names("Linux", "x86_64"))
        with self.assertRaises(ValueError):
            agent.package_names("Windows", "arm64")

    def test_checksum_and_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / agent.package_names("Linux", "x86_64")[0]
            path.write_bytes(b"test-only package")
            digest = hashlib.sha512(path.read_bytes()).hexdigest()
            agent.verify_package(path, digest, [path.name])
            for bad in ("0" * 128, "bad"):
                with self.assertRaises(ValueError):
                    agent.verify_package(path, bad, [path.name])
            with self.assertRaises(ValueError):
                agent.verify_package(path, digest, ["wrong-version.deb"])

    def test_approval_existing_agent_and_admin_required(self):
        with patch.object(agent, "elevated", return_value=True), \
                patch.object(agent, "existing_agent", return_value=True), \
                patch.object(agent.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "--apply"):
                agent.install(Path("fake"), "", "Linux", "amd64", False)
            with self.assertRaisesRegex(ValueError, "Existing"):
                agent.install(Path("fake"), "", "Linux", "amd64", True)
            run.assert_not_called()

    def test_installation_uses_verified_copy_and_clean_environment(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(agent, "elevated", return_value=True), \
                patch.object(agent, "existing_agent", return_value=False), \
                patch.object(agent.subprocess, "run") as run, \
                patch.dict("os.environ", {"WAZUH_MANAGER": "personal.example"}):
            path = Path(tmp) / agent.package_names("Linux", "x86_64")[0]
            path.write_bytes(b"disposable")
            digest = hashlib.sha512(path.read_bytes()).hexdigest()
            agent.install(path, digest, "Linux", "x86_64", True)
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[:2], ["dpkg", "-i"])
            self.assertNotEqual(cmd[-1], str(path))
            self.assertNotIn("WAZUH_MANAGER", run.call_args.kwargs["env"])
