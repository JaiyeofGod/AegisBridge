import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from deploy.native import wazuh_install


class VendorMediaTests(unittest.TestCase):
    def test_digest_target_version_and_tampering(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            files = {}
            for name in wazuh_install.FILES:
                (root / name).write_bytes(name.encode())
                files[name] = hashlib.sha512(name.encode()).hexdigest()
            raw = json.dumps(dict(schema=1, version=wazuh_install.VERSION,
                                  target="linux/amd64", files=files)).encode()
            (root / "wazuh-media.json").write_bytes(raw)
            pin = hashlib.sha512(raw).hexdigest()
            self.assertEqual(wazuh_install.read_media(root, pin, "linux/amd64"), files)
            with self.assertRaises(ValueError):
                wazuh_install.read_media(root, pin, "linux/arm64")
            (root / "wazuh-install.sh").write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                wazuh_install.read_media(root, pin, "linux/amd64")


@unittest.skipUnless(sys.platform == "linux", "Native lifecycle requires Linux")
class LifecycleTests(unittest.TestCase):
    def test_roundtrip_and_reject_corruption(self):
        from deploy.native import lifecycle
        from deploy.native.demo import workspace
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            state = root / "old"
            credentials = workspace(state)
            (state / "postgres").mkdir(mode=0o700)
            (state / "postgres/PG_VERSION").write_text("18\n")
            (state / "nginx.conf").write_text("absolute paths")
            backup = root / "backup"
            pin = lifecycle.backup(state, backup, "demo")
            dest = lifecycle.restore(backup, pin, root / "new", "demo", "18")
            self.assertEqual(workspace(dest), credentials)
            self.assertFalse((dest / "nginx.conf").exists())
            self.assertTrue((state / "nginx.conf").exists())
            with self.assertRaises(ValueError):
                lifecycle.restore(backup, pin, root / "wrong-major", "demo", "19")
            with self.assertRaises(FileExistsError):
                lifecycle.restore(backup, pin, dest, "demo")
            (backup / "state/postgres/PG_VERSION").write_text("19")
            with self.assertRaises(ValueError):
                lifecycle.restore(backup, pin, root / "tampered", "demo")

    def test_live_lock_and_symlink_block(self):
        import fcntl
        from deploy.native import lifecycle
        from deploy.native.demo import workspace
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            state = root / "state"
            workspace(state)
            lock = state / "native.lock"
            lock.touch(mode=0o600)
            with lock.open("rb+") as handle:
                fcntl.flock(handle, fcntl.LOCK_EX)
                with self.assertRaises(BlockingIOError):
                    lifecycle.backup(state, root / "locked", "demo")
            (state / "link").symlink_to("/etc/passwd")
            with self.assertRaises(ValueError):
                lifecycle.backup(state, root / "linked", "demo")

class VMStageTests(unittest.TestCase):
    def test_exact_members_and_reject_links(self):
        import io
        import tarfile
        from deploy.native.vm_stage import unpack
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "vm.tar"
            with tarfile.open(archive, "w") as tar:
                for name in ("kernel", "initrd", "disk.raw"):
                    info = tarfile.TarInfo(name)
                    info.size = 1
                    tar.addfile(info, io.BytesIO(b"x"))
            self.assertEqual((unpack(archive, root / "stage") / "disk.raw").read_bytes(), b"x")
            bad = root / "bad.tar"
            with tarfile.open(bad, "w") as tar:
                info = tarfile.TarInfo("../outside")
                info.size = 1
                tar.addfile(info, io.BytesIO(b"x"))
            with self.assertRaises(ValueError):
                unpack(bad, root / "bad")
            self.assertFalse((root / "outside").exists())

    def test_release_revision_and_zip(self):
        import zipfile
        from deploy.native.media import split
        from deploy.native.release import package
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            src = root / "runtime.tar"
            src.write_bytes(b"fixture")
            media = root / "media"
            pin = split(src, media, "linux/amd64", "a" * 40)
            with self.assertRaises(ValueError):
                package(media, pin, "linux/amd64", "b" * 40, root / "bad.zip", root / "bad")
            checksum = package(media, pin, "linux/amd64", "a" * 40,
                               root / "release.zip", root / "verified")
            self.assertEqual(len(checksum), 128)
            with zipfile.ZipFile(root / "release.zip") as archive:
                self.assertEqual(archive.read("native-digest.txt").decode().strip(), pin)

class SetupTests(unittest.TestCase):
    def test_target_and_dispatch(self):
        from unittest.mock import patch
        from deploy.native import setup
        self.assertEqual(setup.target("Darwin", "arm64"), "macos/arm64")
        self.assertEqual(setup.target("Windows", "AMD64"), "windows/amd64")
        with self.assertRaises(ValueError):
            setup.target("Other", "x86_64")
        with tempfile.TemporaryDirectory() as temp:
            location = Path(temp) / "install"
            with patch("platform.system", return_value="Linux"), patch("platform.machine", return_value="x86_64"):
                with self.assertRaises(ValueError):
                    setup.install(Path(temp), "a" * 128, location, False)
            with patch("platform.system", return_value="Windows"), patch("platform.machine", return_value="AMD64"), patch.object(setup.wsl, "import_preview") as callback:
                setup.install(Path(temp), "a" * 128, location, False)
                callback.assert_called_once_with(Path(temp), "a" * 128,
                                                  location.with_name("install.verified-media"), location)

class BridgeTests(unittest.TestCase):
    def test_bidirectional_relay_and_half_close(self):
        import socket
        import threading
        from deploy.native.vsock_proxy import relay
        left, bridge_left = socket.socketpair()
        bridge_right, right = socket.socketpair()
        thread = threading.Thread(target=relay, args=(bridge_left, bridge_right), daemon=True)
        thread.start()
        with left, right:
            left.settimeout(3)
            right.settimeout(3)
            left.sendall(b"request")
            self.assertEqual(right.recv(7), b"request")
            right.sendall(b"response")
            self.assertEqual(left.recv(8), b"response")
            left.shutdown(socket.SHUT_WR)
            self.assertEqual(right.recv(1), b"")
            right.shutdown(socket.SHUT_WR)
            self.assertEqual(left.recv(1), b"")
        thread.join(timeout=3)
        self.assertFalse(thread.is_alive())
