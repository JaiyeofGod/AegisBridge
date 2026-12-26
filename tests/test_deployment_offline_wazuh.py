"""Offline Wazuh media and fail-closed startup; no real user state."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from deploy.local import offline_bundle as bundle, offline_wazuh as offline, wazuh


class OfflineWazuh(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        self.files = {name: b"disposable fixture" for name in offline.FILES}
        for name, data in self.files.items():
            p = self.media / "wazuh-source" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        self.docker = Mock()
        self.docker.platform.return_value = "linux/amd64"
        images = {name: "sha256:" + "a" * 64 for name in offline.IMAGES}
        self.docker.images.return_value = images
        self.manifest = dict(format=1, platform="linux/amd64", images=images,
                             configuration=offline.hashes(self.files), archive_sha512="b"*128, archive_bytes=1)
        raw = json.dumps(self.manifest).encode()
        (self.media / bundle.MANIFEST).write_bytes(raw)
        self.digest = hashlib.sha512(raw).hexdigest()

    def test_verified_cache_and_modified_config_refusal(self):
        self.assertEqual(offline.verify_media(self.media, self.digest, self.docker)[0], self.files)
        self.docker.verify_images.assert_called_once()
        (self.media / "wazuh-source" / offline.FILES[0]).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            offline.verify_media(self.media, self.digest, self.docker)

    def test_reject_wrong_platform_before_loading(self):
        self.docker.platform.return_value = "linux/arm64"
        with patch.object(bundle, "import_bundle") as load, self.assertRaises(ValueError):
            offline.verify_media(self.media, self.digest, self.docker)
        load.assert_not_called()

    def test_refuse_existing_home_before_media_access(self):
        with patch.object(offline, "verify_media") as verify, self.assertRaises(ValueError):
            offline.prepare(self.media, self.digest, self.docker, self.root)
        verify.assert_not_called()

    def test_source_link_rejected(self):
        file = self.media / "wazuh-source" / offline.FILES[0]
        file.unlink()
        file.symlink_to(self.media / bundle.MANIFEST)
        with self.assertRaises(ValueError):
            offline.load_source(self.media)

    def test_start_no_pull_and_reject_public_network(self):
        home = self.root / "home"
        home.mkdir(mode=0o700)
        (home / "revision").write_text(wazuh.REVISION)
        (home / "offline-images.json").write_text(json.dumps(self.manifest))
        config = {"networks": {"default": {"internal": True}}, "services": {
            name: {"image": "wazuh/" + name.replace(".", "-") + ":" + wazuh.VERSION,
                   "networks": {"default": {}}}
            for name in ("wazuh.manager", "wazuh.indexer", "wazuh.dashboard")}}
        with patch.object(offline, "check_resources"), patch.object(offline, "ensure_network"), \
                patch.object(offline, "command", return_value=json.dumps(config)) as run:
            offline.start(self.docker, home)
            self.assertEqual(run.call_args.args[2:], ("up", "-d", "--no-build", "--pull", "never"))
            config["networks"]["default"]["internal"] = False
            run.return_value = json.dumps(config)
            with self.assertRaises(ValueError):
                offline.start(self.docker, home)

    def test_legacy_start_uses_matching_cached_images_only(self):
        home = self.root / "legacy"
        home.mkdir(mode=0o700)
        (home / "revision").write_text(wazuh.LEGACY_REVISION)
        images = {name: "sha256:" + "a" * 64 for name in offline.release_images(wazuh.LEGACY_REVISION)}
        (home / "offline-images.json").write_text(json.dumps({"images": images, "platform": "linux/amd64"}))
        config = {"networks": {"default": {"internal": True}}, "services": {
            name: {"image": "wazuh/" + name.replace(".", "-") + ":4.14.9",
                   "networks": {"default": {}}}
            for name in ("wazuh.manager", "wazuh.indexer", "wazuh.dashboard")}}
        with patch.object(offline, "check_resources") as resources, patch.object(offline, "ensure_network"), \
                patch.object(offline, "command", return_value=json.dumps(config)) as run:
            offline.start(self.docker, home)
            resources.assert_called_once_with(self.docker, home.parent, wazuh.LEGACY_REVISION)
            self.assertEqual(run.call_args.args[2:], ("up", "-d", "--no-build", "--pull", "never"))
            config["services"]["wazuh.manager"]["image"] = "wazuh/wazuh-manager:4.14.12"
            run.return_value = json.dumps(config)
            with self.assertRaises(ValueError):
                offline.start(self.docker, home)

    def test_certificate_command_is_isolated(self):
        stack = self.root / "stack"
        (stack / "config").mkdir(parents=True)
        def run(*args):
            self.assertIn("none", args)
            self.assertIn("never", args)
            self.assertNotIn("yum install", offline.CERT_SCRIPT)
            folder = stack / "config/wazuh_indexer_ssl_certs"
            for name in wazuh.CERT_FILES:
                (folder / name).write_text("fixture")
        self.docker.run.side_effect = run
        offline.generate(self.docker, stack)


if __name__ == "__main__":
    unittest.main()
