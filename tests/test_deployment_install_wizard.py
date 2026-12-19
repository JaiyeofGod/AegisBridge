"""Graphical install engine tests: synthetic state, no real daemon or account."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from deploy.local import install_wizard as wizard
from deploy.local import offline_bundle as bundle


class WizardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.root = self.home / "private" / "wizard"
        self.images = self.home / "images"
        self.images.mkdir()
        self.expected = {name: "sha256:" + "a" * 64 for name in bundle.IMAGES}
        manifest = {"format": 1, "platform": "linux/amd64", "images": self.expected,
                    "configuration": bundle.config_hashes(), "archive_sha512": "b" * 128,
                    "archive_bytes": 1}
        raw = json.dumps(manifest).encode()
        (self.images / bundle.MANIFEST).write_bytes(raw)
        self.digest = hashlib.sha512(raw).hexdigest()
        self.docker = Mock()
        self.docker.process_options = {}
        self.docker.host = "unix:///var/run/docker.sock"
        self.docker.platform.return_value = "linux/amd64"
        self.docker.images.return_value = self.expected
        self.docker.run.side_effect = lambda *args: '{"ID":"ci-disposable","NCPU":4,"MemTotal":4294967296}' if args[0] == "info" else ""
        self.credentials = wizard.validate_live("Test Owner", "Test Workspace", "owner@example.invalid",
                                                "DisposablePassword42!", "DisposablePassword42!")

    def run_install(self, mode="live", credentials=None, ready=False):
        runner = Mock()
        state = ["ready"] if ready else ["empty", "ready"]
        def execute(parts, **kwargs):
            if parts == wizard.ACCOUNT + ["status"]:
                return SimpleNamespace(stdout=state.pop(0))
            return SimpleNamespace(stdout="")
        runner.side_effect = execute
        with patch.object(wizard, "compose_runner", return_value=runner), \
             patch.object(wizard.start, "verify_offline_config") as verify, \
             patch.object(wizard.start, "post_deploy") as smoke:
            result = wizard.install(self.root, mode, self.images, self.digest, credentials, docker=self.docker)
            verify.assert_called_once()
            smoke.assert_called_once()
        return result, runner

    def test_live_install_recovery_local_stdin_and_retry_preserves_account(self):
        result, runner = self.run_install(credentials=self.credentials)
        self.assertEqual(result["url"], wizard.URLS["live"])
        self.assertEqual(runner.call_args_list[0].args[0],
                         ["up", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "480"])
        recovery = Path(result["recovery"])
        self.assertTrue(recovery.is_file())
        if os.name != "nt":
            self.assertEqual(recovery.stat().st_mode & 0o777, 0o600)
        call = next(c for c in runner.call_args_list if c.args[0] == wizard.ACCOUNT + ["setup"])
        payload = json.loads(call.kwargs["input"])
        self.assertEqual(payload["new_key"], recovery.read_text().strip())
        self.assertNotIn(self.credentials["password"], str(call.args))
        env = self.root / ".env.aegis-live.local"
        before = env.read_bytes()
        again, runner = self.run_install(ready=True)
        self.assertIsNone(again["recovery"])
        self.assertEqual(env.read_bytes(), before)
        self.assertFalse(any(c.args[0][-1] == "setup" for c in runner.call_args_list))

    def test_demo_separate_environment(self):
        result, runner = self.run_install("demo")
        self.assertEqual(result["email"], wizard.DEMO_EMAIL)
        self.assertEqual(len(result["password"]), 64)
        self.assertFalse((self.root / ".env.aegis-live.local").exists())
        self.assertTrue((self.root / ".env.aegis-demo.local").exists())
        self.assertEqual(len(runner.call_args_list), 1)

    def test_existing_workspace_refused_before_import_and_config(self):
        self.docker.run.side_effect = lambda *a: "aegisbridge-live_db\n" if a[0] == "volume" else ""
        with patch.object(bundle, "import_bundle") as load, self.assertRaisesRegex(wizard.SetupError, "existing workspace"):
            wizard.install(self.root, "live", self.images, self.digest, self.credentials, docker=self.docker)
        load.assert_not_called()
        self.assertFalse((self.root / "deploy").exists())
        self.assertFalse((self.root / ".env.aegis-live.local").exists())

    def test_fresh_live_requires_credentials(self):
        with self.assertRaisesRegex(wizard.SetupError, "administrator"):
            wizard.install(self.root, "live", self.images, self.digest, None, docker=self.docker)
        self.assertFalse((self.root / ".env.aegis-live.local").exists())

    def test_engine_mismatch_and_configuration_change_refused(self):
        self.run_install(credentials=self.credentials)
        self.docker.host = "unix:///other.sock"
        with self.assertRaisesRegex(wizard.SetupError, "another local Docker"):
            wizard.install(self.root, "live", self.images, self.digest, None, docker=self.docker)
        self.docker.host = "unix:///var/run/docker.sock"
        (self.root / bundle.CONFIGS[0]).write_text("untrusted content")
        with self.assertRaisesRegex(wizard.SetupError, "configuration differs"):
            wizard.install(self.root, "live", self.images, self.digest, None, docker=self.docker)

    def test_bad_digest_and_conflicting_image_do_not_start(self):
        with self.assertRaisesRegex(ValueError, "Manifest SHA-512"):
            wizard.install(self.root, "live", self.images, "c"*128, self.credentials, docker=self.docker)
        self.docker.images.return_value = {bundle.IMAGES[0]: "sha256:"+"c"*64}
        with patch.object(wizard, "compose_runner") as compose, self.assertRaisesRegex(ValueError, "Existing image tags differ"):
            wizard.install(self.root, "live", self.images, self.digest, self.credentials, docker=self.docker)
        compose.assert_not_called()
        self.assertFalse((self.root / ".env.aegis-live.local").exists())

    def test_failed_setup_preserves_pending_recovery_without_exposing_secret(self):
        with wizard.locked_state(self.root):
            run = Mock(side_effect=[SimpleNamespace(stdout="empty"),
                                   subprocess.CalledProcessError(1, ["docker"], stderr="SECRET")])
            with self.assertRaisesRegex(wizard.SetupError, "pending recovery") as err:
                wizard.setup_account(self.root, run, self.credentials)
            self.assertNotIn("SECRET", str(err.exception))
            self.assertEqual(len(list((self.root / "recovery").glob("*.txt"))), 1)

    def test_validation_and_lock(self):
        with self.assertRaisesRegex(wizard.SetupError, "password"):
            wizard.validate_live("Owner", "Lab", "x@y.example", "short", "short")
        with wizard.locked_state(self.root):
            with self.assertRaisesRegex(wizard.SetupError, "Another setup"):
                with wizard.locked_state(self.root):
                    self.fail("Second lock acquired")

    def test_advisory_lock_released_after_process_exit_and_legacy_refused(self):
        command = [sys.executable, "-c", "import os,sys; from pathlib import Path; "
                   "from deploy.local.install_wizard import locked_state; "
                   "lock=locked_state(Path(sys.argv[1])); lock.__enter__(); os._exit(0)", str(self.root)]
        subprocess.run(command, check=True)
        with wizard.locked_state(self.root):
            self.assertTrue((self.root / ".setup.lock").is_file())
        (self.root / ".setup.lock").write_text("setup in progress\n")
        with self.assertRaisesRegex(wizard.SetupError, "legacy setup lock"):
            with wizard.locked_state(self.root):
                self.fail("Legacy lock was ignored")

    def test_compose_stdin_and_environment_scrubbing(self):
        self.docker.command = ["docker", "--host", "unix:///var/run/docker.sock"]
        self.docker.env = {"LIVE_DB": "unrelated-secret", "COMPOSE_FILE": "bad.yaml", "PATH": "/bin"}
        with patch.object(wizard.subprocess, "run") as sub:
            wizard.compose_runner(self.root, "live", self.root / "env", self.docker)(
                wizard.ACCOUNT + ["setup"], input="synthetic")
            args, kwargs = sub.call_args
            self.assertNotIn("synthetic", args[0])
            self.assertEqual(kwargs["input"], "synthetic")
            self.assertTrue(kwargs["capture_output"])
            self.assertEqual(kwargs["env"], {"PATH": "/bin", "LIVE_INTERNAL": "true"})


if __name__ == "__main__":
    unittest.main()

