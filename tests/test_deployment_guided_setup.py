"""Guided installation preview tests, using only disposable media and mocks."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from deploy.local import release_media, release_signature
import setup_gui
import test_deployment_release_media as fixtures


class GuidedSetupTests(unittest.TestCase):
    # Reuse fixture construction without duplicating the release test cases.
    setUp = fixtures.ReleaseTests.setUp
    app = fixtures.ReleaseTests.app
    runtime = fixtures.ReleaseTests.runtime
    installer = fixtures.ReleaseTests.installer
    prepare = fixtures.ReleaseTests.prepare

    def test_preselect_verified_release_from_arguments_and_environment(self):
        self.prepare()
        digest = release_media.seal(self.root, self.version, self.rev, self.target)
        with patch.object(release_media.runtime_setup, "target", return_value=self.target):
            result, checking = setup_gui.startup_release(
                ["--release", str(self.root), "--release-sha512", digest, "--release-check"], {})
            self.assertEqual(result[0], self.root)
            self.assertEqual(result[1]["target"], self.target)
            self.assertTrue(checking)
            env = {"AEGIS_SETUP_RELEASE": str(self.root), "AEGIS_SETUP_RELEASE_SHA512": digest}
            self.assertEqual(setup_gui.startup_release([], env), (result, False))
            with self.assertRaises(ValueError):
                setup_gui.startup_release([], {**env, "AEGIS_SETUP_RELEASE_SHA512": "0" * 128})
            with self.assertRaises(SystemExit):
                setup_gui.startup_release(["--release", str(self.root)], env)

    def test_signed_media_requires_independent_key_and_cannot_bypass_signature(self):
        self.prepare()
        digest = release_media.seal(self.root, self.version, self.rev, self.target)
        (self.root / release_signature.SIG).write_bytes(b"fixture-signature")
        with patch.object(release_media.runtime_setup, "target", return_value=self.target):
            with self.assertRaises(ValueError):
                setup_gui.selected_release(self.root, digest)
            data = release_media.read_index(self.root, digest, self.target)
            with patch.object(release_signature, "verify", return_value=(digest, data)) as verify:
                selection, check = setup_gui.startup_release(["--release", str(self.root),
                    "--release-public-key", "trusted.pem", "--release-fingerprint", "a" * 64, "--release-check"], {})
                self.assertTrue(check)
                self.assertEqual(selection, (self.root, data))
                verify.assert_called_once()
                with self.assertRaises(ValueError):
                    setup_gui.selected_release(self.root, "0" * 128, "trusted.pem", "a" * 64)

    def test_production_preflight_rejects_stripped_signature_and_unsigned_tamper(self):
        self.prepare()
        digest = release_media.seal(self.root, self.version, self.rev, self.target)
        with patch.object(release_media.runtime_setup, "target", return_value=self.target):
            with self.assertRaises(ValueError):
                setup_gui.selected_release(self.root, digest, require_signature=True)
            (self.root / "application" / "images.tar").write_bytes(b"x" * (self.root / "application" / "images.tar").stat().st_size)
            with self.assertRaises(ValueError):
                setup_gui.selected_release(self.root, digest)

    def test_existing_engine_or_missing_runtime_routing(self):
        app = Mock()
        app.busy = False
        app.mode.get.return_value = "demo"
        app.approval.get.return_value = True
        app.values = {key: Mock() for key in ("directory", "digest", "name", "organization", "email", "password", "confirmation")}
        for value in app.values.values():
            value.get.return_value = ""
        app.values["directory"].get.return_value = str(self.root)
        app.values["digest"].get.return_value = "a" * 128
        app.release = (self.root, {})
        with patch.object(setup_gui, "find_docker", side_effect=setup_gui.wizard.SetupError("Missing engine")):
            setup_gui.App.begin(app)
            app.install_runtime.assert_called_once()
            app.values["password"].set.assert_called_once_with("")
            app.install_runtime.reset_mock()
            app.release = None
            setup_gui.App.begin(app)
            app.install_runtime.assert_not_called()
            app.status.set.assert_called_with("Missing engine")
        with patch.object(setup_gui, "find_docker", return_value="docker"), patch.object(setup_gui.threading, "Thread") as thread:
            app.controls = []
            setup_gui.App.begin(app)
            thread.assert_called_once()
            app.install_runtime.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32" and shutil.which("powershell.exe"), "Windows PowerShell required")
    def test_windows_bootstrap_verify_only_and_reject_tampering(self):
        self.prepare()
        native = os.environ.get("AEGIS_GUIDED_CI_INSTALLER")
        installed = os.environ.get("AEGIS_GUIDED_CI_INSTALLED")
        installer = self.root / "installer" / release_media.TARGETS[self.target]
        if native and installed:
            self.assertEqual(os.environ.get("GITHUB_ACTIONS"), "true")
            shutil.copyfile(native, installer)
        digest = release_media.seal(self.root, self.version, self.rev, self.target)
        script = Path(__file__).resolve().parents[1] / "deploy/local/packaging/install-windows.ps1"
        args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(script),
                "-Release", str(self.root), "-Sha512", digest, "-VerifyOnly"]
        result = subprocess.run(args, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No installation performed", result.stdout)
        if native and installed:
            env = dict(os.environ, AEGIS_SETUP_RELEASE=str(self.root), AEGIS_SETUP_RELEASE_SHA512=digest)
            result = subprocess.run([installed, "--release-check"], env=env, timeout=30)
            self.assertEqual(result.returncode, 0)
            result = subprocess.run([installed, "--release-check"],
                                    env={**env, "AEGIS_SETUP_RELEASE_SHA512": "0" * 128}, timeout=30)
            self.assertNotEqual(result.returncode, 0)
        installer.write_bytes(b"tampered")
        result = subprocess.run(args, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Native installer SHA-512 mismatch", result.stderr)


if __name__ == "__main__":
    unittest.main()

