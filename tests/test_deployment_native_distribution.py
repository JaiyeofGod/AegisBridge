import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from deploy.native import release_manifest, wazuh_dependencies, wazuh_install, wazuh_recovery


class OfflineDistributionTests(unittest.TestCase):
    def test_catalog_vendor_requires_both_independent_pins(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            script = root / "wazuh-install.sh"
            archive = root / "wazuh-offline.tar.gz"
            script.write_bytes(b"script fixture")
            archive.write_bytes(b"archive fixture")
            s, a = (hashlib.sha512(x.read_bytes()).hexdigest() for x in (script, archive))
            with patch.object(wazuh_install, "host_target", return_value="linux/arm64"):
                with self.assertRaises(ValueError):
                    wazuh_install.prepare(root, s, "0" * 128)
                pin = wazuh_install.prepare(root, s, a)
                self.assertEqual(wazuh_install.read_media(root, pin, "linux/arm64"),
                                 {"wazuh-install.sh": s, "wazuh-offline.tar.gz": a})
                archive.write_bytes(b"modified")
                with self.assertRaises(ValueError):
                    wazuh_install.read_media(root, pin, "linux/arm64")

    def test_dependency_os_arch_and_hash_binding(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            package = root / "fixture_1_arm64.deb"
            package.write_bytes(b"fixture")
            identity = {"id": "ubuntu", "version": "24.04", "target": "linux/arm64"}
            meta = {"Package": "fixture", "Version": "1", "Architecture": "arm64"}
            with patch.object(wazuh_dependencies, "platform_id", return_value=identity), patch.object(
                    wazuh_dependencies, "package_info", return_value=meta):
                pin = wazuh_dependencies.prepare(root)
                self.assertEqual(wazuh_dependencies.verify(root, pin), [package.name])
                with patch.object(wazuh_dependencies, "platform_id", return_value={**identity, "target": "linux/amd64"}):
                    with self.assertRaises(ValueError):
                        wazuh_dependencies.verify(root, pin)
                package.write_bytes(b"tampered")
                with self.assertRaises(ValueError):
                    wazuh_dependencies.verify(root, pin)

    def test_backup_archive_rejects_traversal_links_and_duplicate_members(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / "backup.tar"
            def build(extra):
                with tarfile.open(archive, "w") as tar:
                    entry = tarfile.TarInfo("var/ossec")
                    entry.type = tarfile.DIRTYPE
                    tar.addfile(entry)
                    for name, target in extra:
                        entry = tarfile.TarInfo(name)
                        if target:
                            entry.type = tarfile.SYMTYPE
                            entry.linkname = target
                        else:
                            entry.size = 1
                        tar.addfile(entry, None if target else io.BytesIO(b"x"))
            build([("var/ossec/a", None), ("var/ossec/link", "a")])
            wazuh_recovery.validate_archive(archive, ["var/ossec"])
            for extra in ([("../etc/passwd", None)], [("var/ossec/link", "/etc/passwd")],
                          [("var/ossec/link", "../../../etc")],
                          [("var/ossec/link", "a"), ("var/ossec/link/payload", None)],
                          [("var/ossec/a", None), ("var/ossec/a", None)]):
                build(extra)
                with self.assertRaises(ValueError):
                    wazuh_recovery.validate_archive(archive, ["var/ossec"])

    def test_release_manifest_exact_assets_revision_and_tampering(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in release_manifest.ZIPS:
                path = root / name
                path.write_bytes(name.encode())
                (root / (name + ".sha512")).write_text(hashlib.sha512(path.read_bytes()).hexdigest() + "\n")
            revision = "a" * 40
            pin = release_manifest.catalog(root, revision)
            self.assertEqual(release_manifest.verify(root, revision), pin)
            with self.assertRaises(ValueError):
                release_manifest.verify(root, "b" * 40)
            (root / "linux-arm64.zip").write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                release_manifest.verify(root, revision)


if __name__ == "__main__":
    unittest.main()

class ReaderPolicyTests(unittest.TestCase):
    def test_reader_role_has_only_specific_read_patterns(self):
        from deploy.native.wazuh_reader import INDEXES, ROLE
        self.assertEqual(ROLE["cluster_permissions"], ["cluster_composite_ops_ro"])
        self.assertEqual(ROLE["index_permissions"], [
            {"index_patterns": list(INDEXES), "allowed_actions": ["read"]}])
        self.assertEqual(ROLE["tenant_permissions"], [])
        self.assertNotIn("*", INDEXES)
