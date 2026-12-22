"""Offline release and prerequisite regressions; no actual installers or daemon."""
import hashlib
import json
import tempfile
import shutil
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from deploy.local import offline_bundle as bundle, offline_wazuh, prerequisites, release_media


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.target = "windows/amd64"
        self.version = "0.1.0-preview.1"
        self.rev = "a" * 40

    def app(self, name="application", images=bundle.IMAGES, configs=None):
        folder = self.root / name
        folder.mkdir()
        data = b"disposable image archive"
        (folder / bundle.ARCHIVE).write_bytes(data)
        manifest = dict(format=1, platform="linux/amd64",
                        images={n: "sha256:" + "b" * 64 for n in images},
                        configuration=bundle.config_hashes() if configs is None else configs,
                        archive_bytes=len(data), archive_sha512=hashlib.sha512(data).hexdigest())
        (folder / bundle.MANIFEST).write_text(json.dumps(manifest))
        return manifest

    def runtime(self, target=None):
        target = target or self.target
        names = {
            "windows/amd64": ["Docker Desktop Installer.exe"],
            "macos/amd64": ["Docker.dmg"],
            "linux/amd64": ["docker-ce_1.deb", "docker-ce-cli_1.deb",
                            "containerd.io_1.deb", "docker-compose-plugin_1.deb"],
        }[target]
        folder = self.root / "runtime"
        folder.mkdir()
        files = {}
        for name in names:
            path = folder / name
            path.write_bytes(b"dummy package")
            files[name] = bundle.sha512(path)
        (folder / "runtime.json").write_text(json.dumps(dict(format=1, platform=target, files=files)))

    def installer(self, target=None):
        folder = self.root / "installer"
        folder.mkdir()
        (folder / release_media.TARGETS[target or self.target]).write_bytes(b"dummy installer")

    def prepare(self):
        self.app()
        self.runtime()
        self.installer()

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL required for signature fixture")
    def test_signed_release_tamper_and_trust(self):
        from deploy.local import release_signature as signatures
        self.prepare()
        digest = release_media.seal(self.root, self.version, self.rev, self.target)
        with tempfile.TemporaryDirectory() as outside:
            private, public = Path(outside) / "key.pem", Path(outside) / "public.pem"
            subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(private)], check=True, capture_output=True)
            subprocess.run(["openssl", "pkey", "-in", str(private), "-pubout", "-out", str(public)], check=True, capture_output=True)
            pin = signatures.fingerprint(public)
            with self.assertRaises(ValueError):
                signatures.sign(self.root, digest, self.target, private, public, "0" * 64)
            signatures.sign(self.root, digest, self.target, private, public, pin)
            self.assertEqual(signatures.verify(self.root, self.target, public, pin)[0], digest)
            with self.assertRaises(ValueError):
                signatures.verify(self.root, self.target, public, "0" * 64)
            extra = self.root / "extra"
            extra.write_text("disposable unexpected file")
            with self.assertRaisesRegex(ValueError, "Unexpected file"):
                signatures.verify(self.root, self.target, public, pin)
            extra.unlink()
            archive = self.root / "application" / bundle.ARCHIVE
            previous = archive.read_bytes()
            archive.write_bytes(b"x" * len(previous))
            with self.assertRaises(ValueError):
                signatures.verify(self.root, self.target, public, pin)
            archive.write_bytes(previous)
            path = self.root / signatures.SIG
            path.write_bytes(b"x" * 64)
            with self.assertRaises(subprocess.CalledProcessError):
                signatures.verify(self.root, self.target, public, pin)

    def test_seal_and_read_windows(self):
        self.prepare()
        digest = release_media.seal(self.root, self.version, self.rev, self.target)
        data = release_media.read_index(self.root, digest, self.target)
        self.assertEqual(data["version"], self.version)
        self.assertEqual(data["revision"], self.rev)
        self.assertEqual(set(data["components"]), {"application", "runtime", "installer"})
        release_media.validate_components(self.root, data, verify_bytes=True)
        with self.assertRaisesRegex(ValueError, "already exists"):
            release_media.seal(self.root, self.version, self.rev, self.target)
        with self.assertRaisesRegex(ValueError, "target"):
            release_media.read_index(self.root, digest, "macos/amd64")
        with self.assertRaisesRegex(ValueError, "SHA-512"):
            release_media.read_index(self.root, "c" * 128, self.target)

    def test_assemble_only_allowlisted_files_and_preserves_source(self):
        self.prepare()
        installer = self.root / "installer" / release_media.TARGETS[self.target]
        digests = dict(application=bundle.sha512(self.root / "application" / bundle.MANIFEST),
                       runtime=bundle.sha512(self.root / "runtime" / "runtime.json"),
                       installer=bundle.sha512(installer))
        (self.root / "application" / "private.env").write_text("not release data")
        out = self.root / "built"
        digest = release_media.assemble(out, self.version, self.rev, self.target,
                                        self.root / "application", self.root / "runtime", installer, digests)
        release_media.read_index(out, digest, self.target)
        self.assertFalse((out / "application" / "private.env").exists())
        self.assertTrue((self.root / "application" / "private.env").exists())
        (self.root / "runtime" / "Docker Desktop Installer.exe").write_bytes(b"bad")
        out = self.root / "bad"
        with self.assertRaisesRegex(ValueError, "Runtime package"):
            release_media.assemble(out, self.version, self.rev, self.target,
                                   self.root / "application", self.root / "runtime", installer, digests)
        self.assertFalse(out.exists())

    def test_tampered_child_manifest_and_runtime_bytes(self):
        self.prepare()
        digest = release_media.seal(self.root, self.version, self.rev, self.target)
        data = release_media.read_index(self.root, digest, self.target)
        (self.root / "runtime" / "Docker Desktop Installer.exe").write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "Runtime package"):
            release_media.validate_components(self.root, data, verify_bytes=True)
        path = self.root / "application" / "manifest.json"
        path.write_text(path.read_text() + " ")
        with self.assertRaisesRegex(ValueError, "Manifest SHA-512"):
            release_media.read_index(self.root, digest, self.target)

    def test_rejects_incomplete_or_tampered_archive_without_sealing(self):
        self.prepare()
        archive = self.root / "application" / bundle.ARCHIVE
        archive.write_bytes(b"x" * archive.stat().st_size)
        with self.assertRaisesRegex(ValueError, "archive SHA-512"):
            release_media.seal(self.root, self.version, self.rev, self.target)
        self.assertFalse((self.root / release_media.INDEX).exists())

    def test_linux_requires_wazuh_and_verifies_source_bytes(self):
        target = "linux/amd64"
        self.app()
        self.runtime(target)
        self.installer(target)
        with self.assertRaisesRegex(ValueError, "missing"):
            release_media.seal(self.root, self.version, self.rev, target)
        files = {name: b"fixture" for name in offline_wazuh.FILES}
        self.app("wazuh", offline_wazuh.IMAGES, offline_wazuh.hashes(files))
        for name, contents in files.items():
            path = self.root / "wazuh" / "wazuh-source" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(contents)
        digest = release_media.seal(self.root, self.version, self.rev, target)
        data = release_media.read_index(self.root, digest, target)
        self.assertIn("wazuh", data["components"])
        (self.root / "wazuh" / "wazuh-source" / offline_wazuh.FILES[0]).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "configuration"):
            release_media.read_index(self.root, digest, target)


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.docker = Mock()
        self.docker.platform.return_value = "linux/amd64"
        self.docker.run.return_value = json.dumps({"NCPU": 4, "MemTotal": 4 * prerequisites.GIB})
        self.manifest = dict(platform="linux/amd64", images={"demo:latest": "sha256:" + "a" * 64},
                             archive_bytes=100)
        self.docker.images.return_value = {}

    def test_preflight_staging_and_cache(self):
        with patch.object(prerequisites.shutil, "disk_usage", return_value=SimpleNamespace(free=2 * prerequisites.GIB)):
            self.assertFalse(prerequisites.check(self.docker, self.manifest)["cached"])
        self.docker.images.return_value = self.manifest["images"]
        with patch.object(prerequisites.shutil, "disk_usage") as disk:
            self.assertTrue(prerequisites.check(self.docker, self.manifest)["cached"])
            disk.assert_not_called()
            self.docker.verify_images.assert_called_once()

    def test_insufficient_space_resources_and_conflicts(self):
        with patch.object(prerequisites.shutil, "disk_usage", return_value=SimpleNamespace(free=100)):
            with self.assertRaisesRegex(ValueError, "staging space"):
                prerequisites.check(self.docker, self.manifest)
        self.docker.images.return_value = {"demo:latest": "sha256:" + "b" * 64}
        with self.assertRaisesRegex(ValueError, "Existing image tags"):
            prerequisites.check(self.docker, self.manifest)
        self.docker.run.return_value = json.dumps({"NCPU": 1, "MemTotal": prerequisites.GIB})
        with self.assertRaisesRegex(ValueError, "Allocate"):
            prerequisites.check(self.docker, self.manifest)
        self.docker.verify_images.assert_not_called()


if __name__ == "__main__":
    unittest.main()
