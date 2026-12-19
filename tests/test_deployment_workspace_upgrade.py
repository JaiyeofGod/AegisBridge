"""Cold update state-machine regressions using disposable mocked Docker state."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from deploy.local import install_wizard as wizard, offline_bundle as bundle
from deploy.local import workspace_lifecycle as life, workspace_upgrade as upgrade


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "workspace"
        self.root.mkdir(mode=0o700)
        (self.root / ".env.aegis-live.local").write_text("LIVE_WAZUH=false\n")
        self.old = dict(platform="linux/amd64", configuration=bundle.config_hashes(),
                        images={n: "sha256:" + "a" * 64 for n in bundle.IMAGES})
        self.new = {**self.old, "images": {**self.old["images"],
                    "aegisbridge-live-api:latest": "sha256:" + "b" * 64}}
        self.images = dict(self.old["images"])
        life.remember(self.root, self.old)
        self.docker = Mock()
        self.docker.images.side_effect = lambda: dict(self.images)
        self.run = Mock(return_value=SimpleNamespace(stdout="ready"))
        self.docker.run.side_effect = self.commands
        self.docker.verify_images.side_effect = self.verify_images

    def commands(self, *parts):
        if parts[:2] == ("image", "tag"):
            self.images[parts[3]] = parts[2]
        return ""

    def verify_images(self, expected, platform):
        self.assertEqual(platform, "linux/amd64")
        self.assertEqual({name: self.images.get(name) for name in expected}, expected)

    def apply_bundle(self, *args, **kwargs):
        self.assertEqual(kwargs["replace"], {"aegisbridge-live-api:latest": self.old["images"]["aegisbridge-live-api:latest"]})
        self.images.update(self.new["images"])

    def run_update(self, import_effect=None):
        with patch.object(bundle, "read_manifest", return_value=self.new), \
                patch.object(life, "installed", return_value=(self.run, self.old)), \
                patch.object(wizard, "detect_existing"), patch.object(upgrade, "clone_volume") as clone, \
                patch.object(bundle, "import_bundle", side_effect=import_effect or self.apply_bundle):
            upgrade.update(self.root, self.root, "a" * 128, self.docker)
        return clone

    def test_update_clones_data_and_rollback_retains_generations(self):
        clone = self.run_update()
        self.assertEqual(clone.call_count, 2)
        self.assertEqual(json.loads((self.root / life.MARKER).read_text()), self.new)
        record = upgrade.journal(self.root)
        self.assertEqual(record["state"], "ready")
        self.assertEqual(wizard.volume_names(self.root, "live"), record["generation"]["live"])
        override = wizard.generation_override(self.root, "live")
        self.assertTrue(json.loads(override.read_text())["volumes"]["db"]["external"])
        upgrade.require_idle(self.root)
        with patch.object(wizard, "bind_engine"), patch.object(upgrade, "inspect_volume") as inspect:
            upgrade.rollback(self.root, self.docker)
        self.assertEqual(inspect.call_count, 2)
        self.assertEqual(wizard.volume_names(self.root, "live"), record["original"]["live"])
        self.assertIsNone(wizard.generation_override(self.root, "live"))
        self.assertEqual(json.loads((self.root / life.MARKER).read_text()), self.old)
        self.assertEqual(upgrade.journal(self.root)["state"], "rolled_back")
        self.assertFalse(any("down" in c.args or "rm" in c.args for c in self.docker.run.call_args_list))
        with patch.object(wizard, "bind_engine"), patch.object(life, "installed", return_value=(self.run, self.old)), \
                patch.object(upgrade.start, "post_deploy"):
            upgrade.finish(self.root, self.docker)
        self.assertIsNone(upgrade.journal(self.root))
        self.assertEqual(len(list((self.root / "upgrade-history").glob("*.json"))), 1)

    def test_interrupted_import_blocks_start_until_rollback(self):
        def fail(*a, **kw):
            self.apply_bundle(*a, **kw)
            raise ValueError("synthetic interrupted import")
        with self.assertRaisesRegex(ValueError, "interrupted"):
            self.run_update(fail)
        with self.assertRaisesRegex(wizard.SetupError, "interrupted"):
            upgrade.require_idle(self.root)
        with patch.object(wizard, "bind_engine"), patch.object(upgrade, "inspect_volume"):
            upgrade.rollback(self.root, self.docker)
        upgrade.require_idle(self.root)
        self.assertEqual(wizard.volume_names(self.root, "live")["db"], "aegisbridge-live_db")
        self.assertEqual(self.images["aegisbridge-live-api:latest"], self.old["images"]["aegisbridge-live-api:latest"])

    def test_reject_running_or_shared_image_change_without_mutation(self):
        self.docker.run.side_effect = lambda *parts: "running" if parts[0] == "ps" else ""
        with self.assertRaisesRegex(wizard.SetupError, "Stop both"):
            self.run_update()
        self.assertFalse((self.root / upgrade.JOURNAL).exists())
        self.docker.run.side_effect = self.commands
        self.new["images"]["postgres:18"] = "sha256:" + "c" * 64
        with self.assertRaisesRegex(wizard.SetupError, "Shared runtime"):
            self.run_update()
        self.assertFalse((self.root / upgrade.JOURNAL).exists())
        self.assertEqual(self.images, self.old["images"])

    def test_refuse_invalid_journal_and_external_volume_name(self):
        self.run_update()
        record = upgrade.journal(self.root)
        record["original"]["live"]["db"] = "unrelated"
        (self.root / upgrade.JOURNAL).write_text(json.dumps(record))
        with self.assertRaisesRegex(wizard.SetupError, "Invalid"):
            upgrade.require_idle(self.root)
        (self.root / "volumes-live.json").write_text(json.dumps({"db": "unrelated", "objects": "aegisbridge-live_objects"}))
        with self.assertRaisesRegex(wizard.SetupError, "Invalid"):
            wizard.volume_names(self.root, "live")

    def test_copy_volume_read_only_and_no_network(self):
        with patch.object(upgrade, "inspect_volume"):
            upgrade.clone_volume(self.docker, "live", "db", "aegisbridge-live_db",
                                 "aegisbridge-live_db_gen_" + "a" * 24, self.old["images"]["postgres:18"])
        cmd = self.docker.run.call_args.args
        self.assertIn("type=volume,src=aegisbridge-live_db,dst=/old,readonly", cmd)
        self.assertIn("none", cmd)
        self.assertIn("never", cmd)
        self.assertIn("set -o pipefail", cmd[-1])


if __name__ == "__main__":
    unittest.main()
