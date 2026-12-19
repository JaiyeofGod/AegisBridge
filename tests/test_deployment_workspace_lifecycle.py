"""Safe desktop lifecycle regression tests (disposable mocks)."""
import json
import subprocess
import tempfile
import tarfile
import io
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from deploy.local import offline_bundle as bundle, workspace_lifecycle as life, install_wizard as wizard, offline_wazuh as offline


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "workspace"
        self.root.mkdir(mode=0o700)
        self.docker = Mock()
        self.manifest = dict(platform="linux/amd64", configuration=bundle.config_hashes(),
                             images={name: "sha256:"+"a"*64 for name in bundle.IMAGES})
        self.run = Mock(return_value=SimpleNamespace(stdout=""))

    def test_manifest_persisted_without_silent_replacement(self):
        life.remember(self.root, self.manifest)
        life.remember(self.root, self.manifest)
        changed = dict(self.manifest, platform="linux/arm64")
        with self.assertRaises(wizard.SetupError):
            life.remember(self.root, changed)
        self.assertEqual(json.loads((self.root / life.MARKER).read_text()), self.manifest)

    def test_stop_and_non_destructive_uninstall(self):
        with patch.object(life, "installed", return_value=(self.run, self.manifest)):
            life.execute(self.root, "live", "stop", self.docker)
            self.run.assert_called_once_with(["stop"])
            self.run.reset_mock()
            life.execute(self.root, "live", "uninstall", self.docker)
            self.run.assert_called_once_with(["down", "--remove-orphans"])

    def test_resume_and_status(self):
        self.run.return_value = SimpleNamespace(stdout="ready")
        (self.root / ".env.aegis-live.local").write_text("LIVE_WAZUH=false\n")
        with patch.object(life, "installed", return_value=(self.run, self.manifest)), patch.object(life.start, "post_deploy"):
            result = life.execute(self.root, "live", "start", self.docker)
        self.assertEqual(result["url"], wizard.URLS["live"])
        self.assertEqual(self.run.call_args_list[0].args[0],
                         ["up", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "480"])

    def test_recovery_private_stdin_and_pending_file(self):
        values = {"email": "test@smoke.example", "password": "disposable-password", "key": "a"*64}
        self.run.side_effect = [SimpleNamespace(stdout="ready"), SimpleNamespace(stdout="")]
        path = Path(life.reset_account(self.root, self.run, values))
        sent = self.run.call_args.kwargs["input"]
        self.assertEqual(json.loads(sent)["new_key"], path.read_text().strip())
        self.assertNotIn(values["password"], repr(self.run.call_args.args))
        self.run.side_effect = [SimpleNamespace(stdout="ready"), subprocess.CalledProcessError(1, ["docker"])]
        with self.assertRaises(wizard.SetupError):
            life.reset_account(self.root, self.run, values)
        self.assertEqual(len(list(path.parent.glob("*.txt"))), 2)

    def test_monitoring_bootstrap_connects_only_local_reader(self):
        path = self.root / ".env.aegis-live.local"
        path.write_text("LIVE_DB=disposable\nLIVE_WAZUH=false\nLIVE_FINDINGS=false\nLIVE_MONITORING=false\n")
        def provision(folder, digest, docker, home):
            home.mkdir()
            (home / "credentials.json").write_text(json.dumps({"reader": "disposable-reader"}))
            ca = home / "config/wazuh_indexer_ssl_certs/root-ca.pem"
            ca.parent.mkdir(parents=True)
            ca.write_bytes(b"disposable public certificate")
        with patch.object(life, "installed", return_value=(self.run, self.manifest)), \
                patch.object(offline, "prepare", side_effect=provision), patch.object(offline, "start"), \
                patch.object(wizard, "compose_runner", return_value=self.run), \
                patch.object(life.start, "verify_offline_config") as verify, patch.object(life.start, "post_deploy"):
            result = life.setup_monitoring(self.root, self.root, "a"*128, self.docker)
        self.assertIn("LIVE_INDEXER=https://wazuh.indexer:9200", path.read_text())
        self.assertIn("LIVE_DB=disposable", path.read_text())
        self.assertIn("LIVE_FINDINGS=false", path.read_text())
        self.assertTrue((self.root / "deploy/local/certs/wazuh.pem").is_file())
        verify.assert_called_once_with("live", self.run, self.docker, True)
        self.assertEqual(result["url"], wizard.URLS["live"])

    def test_archive_validation_refuses_links_and_traversal(self):
        path = self.root / "archive.tar"
        for name, kind in (("../escape", tarfile.REGTYPE), ("link", tarfile.SYMTYPE)):
            with tarfile.open(path, "w") as archive:
                item = tarfile.TarInfo(name)
                item.type = kind
                item.linkname = "/outside"
                archive.addfile(item, io.BytesIO(b""))
            with self.assertRaises(wizard.SetupError):
                life.validate_archive(path)
        with tarfile.open(path, "w") as archive:
            archive.addfile(tarfile.TarInfo("safe"), io.BytesIO(b""))
        life.validate_archive(path)

    def test_backup_refuses_running_workspace(self):
        self.run.return_value = SimpleNamespace(stdout="api")
        with self.assertRaisesRegex(wizard.SetupError, "Stop"):
            life.backup(self.root, "live", self.docker, self.run, self.manifest)
        self.docker.run.assert_not_called()

    def test_backup_volume_refusal_for_nonmanaged_volume(self):
        (self.root / ".env.aegis-demo.local").write_text("DEMO_DB=disposable\n")
        self.docker.run.return_value = json.dumps([{"Name": "aegisbridge-demo_db", "Driver": "local",
                                                  "Options": {"device": "/unrelated"}}])
        with patch.object(life.subprocess, "run") as run, self.assertRaises(wizard.SetupError):
            life.backup(self.root, "demo", self.docker, self.run, self.manifest)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
