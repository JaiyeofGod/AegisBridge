"""Disposable tests: no real images, secrets, volumes or Docker daemon."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from deploy.local import offline_bundle as bundle

IDENTITY = "sha256:" + "a" * 64


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "bundle"
        self.docker = Mock()
        self.docker.platform.return_value = "linux/amd64"
        self.docker.images.return_value = {name: IDENTITY for name in bundle.IMAGES}
        def save(*args):
            if args[:2] == ("image", "save"):
                Path(args[3]).write_bytes(b"disposable archive")
        self.docker.run.side_effect = save

    def export(self):
        return bundle.export_bundle(self.path, self.docker)

    def test_roundtrip_and_scope(self):
        digest = self.export()
        args = self.docker.run.call_args.args
        self.assertEqual(args[:3], ("image", "save", "--output"))
        self.assertEqual(args[4:], bundle.IMAGES)
        self.assertEqual(set(p.name for p in self.path.iterdir()), {bundle.ARCHIVE, bundle.MANIFEST})
        self.docker.images.return_value = {}
        bundle.import_bundle(self.path, digest, self.docker)
        args = self.docker.run.call_args.args
        self.assertEqual(args[:3], ("image", "load", "--input"))
        self.assertNotEqual(Path(args[3]), self.path / bundle.ARCHIVE)
        self.assertFalse(Path(args[3]).exists())
        self.docker.verify_images.assert_called_with(
            {name: IDENTITY for name in bundle.IMAGES}, "linux/amd64")

    def test_corrupt_archive_never_loads(self):
        digest = self.export()
        archive = self.path / bundle.ARCHIVE
        data = archive.read_bytes()
        archive.write_bytes(b"X" + data[1:])
        self.docker.run.reset_mock()
        with self.assertRaisesRegex(ValueError, "SHA-512 mismatch"):
            bundle.import_bundle(self.path, digest, self.docker)
        self.docker.run.assert_not_called()

    def test_untrusted_manifest_never_loads(self):
        digest = self.export()
        (self.path / bundle.MANIFEST).write_text("{}")
        self.docker.run.reset_mock()
        with self.assertRaisesRegex(ValueError, "Manifest SHA-512"):
            bundle.import_bundle(self.path, digest, self.docker)
        self.docker.run.assert_not_called()

    def test_reject_wrong_platform_and_tag_conflict(self):
        digest = self.export()
        self.docker.run.reset_mock()
        self.docker.platform.return_value = "linux/arm64"
        with self.assertRaisesRegex(ValueError, "platform"):
            bundle.import_bundle(self.path, digest, self.docker)
        self.docker.platform.return_value = "linux/amd64"
        self.docker.images.return_value = {bundle.IMAGES[0]: "sha256:" + "b" * 64}
        with self.assertRaisesRegex(ValueError, "overwrite"):
            bundle.import_bundle(self.path, digest, self.docker)
        self.docker.run.assert_not_called()

    def test_authentic_but_incompatible_manifest(self):
        self.export()
        manifest = self.path / bundle.MANIFEST
        obj = json.loads(manifest.read_text())
        obj["images"]["unrelated:latest"] = IDENTITY
        manifest.write_text(json.dumps(obj))
        self.docker.run.reset_mock()
        with self.assertRaisesRegex(ValueError, "image set"):
            bundle.import_bundle(self.path, hashlib.sha512(manifest.read_bytes()).hexdigest(), self.docker)
        self.docker.run.assert_not_called()

    def test_missing_images_and_existing_destination_are_safe(self):
        self.docker.images.return_value = {}
        with self.assertRaisesRegex(ValueError, "missing"):
            self.export()
        self.assertFalse(self.path.exists())
        self.docker.images.return_value = {name: IDENTITY for name in bundle.IMAGES}
        self.path.mkdir()
        marker = self.path / "keep"
        marker.write_text("preserve")
        with self.assertRaises(FileExistsError):
            self.export()
        self.assertEqual(marker.read_text(), "preserve")

    def test_local_engine_boundaries(self):
        for endpoint in ("unix:///var/run/docker.sock", "npipe:////./pipe/docker_engine",
                         "npipe:////./pipe/dockerDesktopLinuxEngine"):
            self.assertTrue(bundle.local_host(endpoint))
        for endpoint in ("ssh://remote", "tcp://localhost:2375", "npipe:////server/pipe/docker_engine",
                         "unix://", "", None):
            self.assertFalse(bundle.local_host(endpoint))
        with patch.dict("os.environ", {"DOCKER_CONTEXT": "remote"}):
            with patch.object(bundle.subprocess, "run") as run:
                with self.assertRaisesRegex(ValueError, "unset"):
                    bundle.LocalDocker()
                run.assert_not_called()

    def test_config_hash_binding(self):
        digest = self.export()
        self.docker.run.reset_mock()
        with patch.object(bundle, "config_hashes", return_value={}):
            with self.assertRaisesRegex(ValueError, "configuration"):
                bundle.import_bundle(self.path, digest, self.docker)
        self.docker.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
