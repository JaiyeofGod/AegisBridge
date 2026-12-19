"""Offline endpoint media tests using disposable bytes, never real keys."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deploy.local import endpoint_media as media
from deploy.local.agent import package_names


def sha(path):
    return hashlib.sha512(path.read_bytes()).hexdigest()


class EndpointMediaTests(unittest.TestCase):
    def fixture(self, root, target):
        system, machine, helper = media.TARGETS[target]
        helper = root / helper
        package = root / package_names(system, machine)[0]
        helper.write_bytes(b"disposable helper")
        package.write_bytes(b"disposable package")
        return helper, package

    def test_all_targets_and_tamper(self):
        for target in media.TARGETS:
            with self.subTest(target=target), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                helper, package = self.fixture(root, target)
                kit = root / "kit"
                digest = media.assemble(kit, target, helper, package, sha(helper), sha(package))
                self.assertEqual(media.verify(kit, digest, target)["target"], target)
                with self.assertRaises(ValueError):
                    media.verify(kit, digest, "wrong")
                with self.assertRaises(FileExistsError):
                    media.assemble(kit, target, helper, package, sha(helper), sha(package))
                (kit / package.name).write_bytes(b"tampered")
                with self.assertRaisesRegex(ValueError, "package SHA-512"):
                    media.verify(kit, digest)

    def test_reject_extra_file_and_helper_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = "windows/amd64"
            helper, package = self.fixture(root, target)
            kit = root / "kit"
            digest = media.assemble(kit, target, helper, package, sha(helper), sha(package))
            extra = kit / "unexpected.key"
            extra.write_bytes(b"disposable fixture")
            with self.assertRaisesRegex(ValueError, "Unexpected"):
                media.verify(kit, digest)
            extra.unlink()
            (kit / helper.name).write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "helper SHA-512"):
                media.verify(kit, digest)

    def test_wrong_input_digest_and_untrusted_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            helper, package = self.fixture(root, "linux/amd64")
            kit = root / "kit"
            with self.assertRaises(ValueError):
                media.assemble(kit, "linux/amd64", helper, package, "0" * 128, sha(package))
            self.assertFalse(kit.exists())
            digest = media.assemble(kit, "linux/amd64", helper, package, sha(helper), sha(package))
            catalog = kit / media.MANIFEST
            data = json.loads(catalog.read_text())
            data["package"] = "../other"
            catalog.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "catalog digest"):
                media.verify(kit, digest)
            with self.assertRaisesRegex(ValueError, "filename"):
                media.verify(kit, sha(catalog))

    def test_failed_staging_does_not_leave_kit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            helper, package = self.fixture(root, "linux/amd64")
            kit = root / "kit"
            with patch.object(media, "verify", side_effect=ValueError("failed staged verification")):
                with self.assertRaises(ValueError):
                    media.assemble(kit, "linux/amd64", helper, package, sha(helper), sha(package))
            self.assertFalse(kit.exists())
