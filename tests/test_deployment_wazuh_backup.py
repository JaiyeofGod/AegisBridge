"""Archive safety tests; no live Docker or credentials."""
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from deploy.local import offline_bundle as bundle, wazuh, wazuh_backup as backup


def tar(path, names):
    with tarfile.open(path, "w") as archive:
        for name in names:
            item = tarfile.TarInfo(name)
            item.size = 1
            archive.addfile(item, io.BytesIO(b"x"))


class WazuhBackupTests(unittest.TestCase):
    def test_catalog_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            tar(folder / "stack.tar", ["revision", "credentials.json", "docker-compose.yml"])
            tar(folder / "test.tar", ["a"])
            (folder / "retired.json").write_text("[]")
            data = dict(format=1, revision=wazuh.REVISION, platform="linux/amd64",
                        images={name: "sha256:" + "a" * 64 for name in backup.REQUIRED_IMAGES},
                        volumes={"test": wazuh.PROJECT + "_test"},
                        files={p.name: bundle.sha512(p) for p in folder.iterdir()})
            catalog = folder / backup.MANIFEST
            catalog.write_text(json.dumps(data))
            digest = bundle.sha512(catalog)
            self.assertEqual(backup.verify(folder, digest), data)
            (folder / "test.tar").write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "digest"):
                backup.verify(folder, digest)

    def test_legacy_catalog_requires_matching_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            tar(folder / "stack.tar", ["revision", "credentials.json", "docker-compose.yml"])
            tar(folder / "test.tar", ["a"])
            (folder / "retired.json").write_text("[]")
            legacy, _ = backup.expected_images(wazuh.LEGACY_REVISION)
            data = dict(format=1, revision=wazuh.LEGACY_REVISION, platform="linux/amd64",
                        images={name: "sha256:" + "a" * 64 for name in legacy},
                        volumes={"test": wazuh.PROJECT + "_test"},
                        files={p.name: bundle.sha512(p) for p in folder.iterdir()})
            catalog = folder / backup.MANIFEST
            catalog.write_text(json.dumps(data))
            self.assertEqual(backup.verify(folder, bundle.sha512(catalog)), data)
            data["revision"] = wazuh.REVISION
            catalog.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                backup.verify(folder, bundle.sha512(catalog))

    def test_traversal_and_symlink_descendant_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "archive.tar"
            tar(path, ["../outside"])
            with self.assertRaises(ValueError):
                backup.safe_archive(path)
            with tarfile.open(path, "w") as archive:
                link = tarfile.TarInfo("link")
                link.type = tarfile.SYMTYPE
                link.linkname = "safe"
                archive.addfile(link)
                child = tarfile.TarInfo("link/child")
                archive.addfile(child)
            with self.assertRaises(ValueError):
                backup.safe_archive(path)
