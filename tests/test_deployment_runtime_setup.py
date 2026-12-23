"""Trusted runtime media validation; no elevation or installer on CI."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from deploy.local import runtime_setup as runtime


class RuntimeSetup(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.name = "Docker Desktop Installer.exe"
        (self.folder / self.name).write_bytes(b"synthetic installer")
        self.manifest = dict(format=1, platform="windows/amd64",
                             files={self.name: hashlib.sha512(b"synthetic installer").hexdigest()})
        self.digest = self.write_manifest()

    def write_manifest(self):
        raw = json.dumps(self.manifest).encode()
        (self.folder / "runtime.json").write_bytes(raw)
        return hashlib.sha512(raw).hexdigest()

    def test_requires_approval(self):
        with patch.object(runtime, "run") as run, self.assertRaises(ValueError):
            runtime.install(self.folder, self.digest)
        run.assert_not_called()

    def test_verified_windows_installer_invoked_without_accept_license(self):
        with patch.object(runtime, "target", return_value="windows/amd64"), patch.object(runtime, "run") as run:
            runtime.install(self.folder, self.digest, authorized=True)
        self.assertEqual(Path(run.call_args.args[0][0]).name, self.name)
        self.assertEqual(run.call_args.args[0][1:], ["install", "--backend=wsl-2"])

    def test_tampered_runtime_never_executes(self):
        (self.folder / self.name).write_bytes(b"tampered")
        with patch.object(runtime, "target", return_value="windows/amd64"), patch.object(runtime, "run") as run:
            with self.assertRaises(ValueError):
                runtime.install(self.folder, self.digest, authorized=True)
        run.assert_not_called()

    def test_local_wsl_package_optional_and_verified(self):
        wsl = self.folder / "wsl.msi"
        wsl.write_bytes(b"synthetic MSI")
        self.manifest["files"][wsl.name] = hashlib.sha512(wsl.read_bytes()).hexdigest()
        with patch.object(runtime, "target", return_value="windows/amd64"), patch.object(runtime, "run") as run:
            runtime.install(self.folder, self.write_manifest(), authorized=True)
        self.assertEqual(run.call_args_list[0].args[0][:2], ["msiexec.exe", "/i"])
        self.assertEqual(Path(run.call_args_list[0].args[0][2]).name, "wsl.msi")

    def test_linux_plan_rejects_external_dependencies(self):
        execute = Mock(side_effect=[
            Mock(stdout="Package: docker-ce\nVersion: 1\nArchitecture: amd64\n"),
            Mock(stdout="Inst docker-ce (1 local-deb [amd64])\nInst missing (2 repo [amd64])\n"),
        ])
        with self.assertRaises(ValueError):
            runtime.linux_dependency_plan(self.folder, {"docker-ce_1.deb": "fixture"}, execute=execute)
        execute = Mock(side_effect=[
            Mock(stdout="Package: docker-ce\nVersion: 1\nArchitecture: amd64\n"),
            Mock(stdout="Inst docker-ce (1 local-deb [amd64])\n"),
        ])
        self.assertEqual(runtime.linux_dependency_plan(self.folder, {"docker-ce_1.deb": "fixture"}, execute=execute), 1)
        self.assertIn("--no-download", execute.call_args.args[0])

    def test_wrong_platform_or_traversal_rejected(self):
        with self.assertRaises(ValueError):
            runtime.read_manifest(self.folder, self.digest, "macos/arm64")
        self.manifest["files"]["../other.exe"] = "a"*128
        with self.assertRaises(ValueError):
            runtime.read_manifest(self.folder, self.write_manifest(), "windows/amd64")


if __name__ == "__main__":
    unittest.main()

