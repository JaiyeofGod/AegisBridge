"""Regression coverage for the opt-in local Mac Demo credential lane."""
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from deploy.native import demo_credentials, setup


class DemoCredentialDeliveryTests(unittest.TestCase):
    def test_fixed_host_delivery_and_acknowledgement(self):
        password = "a1" * 32
        connection = MagicMock()
        connection.__enter__.return_value = connection
        connection.recv.return_value = b"\x01"
        with patch.object(socket, "AF_VSOCK", 40, create=True), \
             patch.object(socket, "VMADDR_CID_HOST", 2, create=True), \
             patch.object(socket, "socket", return_value=connection) as factory:
            demo_credentials.deliver(password)
        factory.assert_called_once_with(40, socket.SOCK_STREAM)
        connection.connect.assert_called_once_with((2, 8790))
        connection.settimeout.assert_called_once_with(10)
        connection.sendall.assert_called_once_with(password.encode("ascii"))
        connection.shutdown.assert_called_once_with(socket.SHUT_WR)
        connection.recv.assert_called_once_with(1)

    def test_invalid_secret_never_opens_socket(self):
        with patch.object(socket, "socket") as factory:
            for value in ("", "z" * 64, "a" * 65, "a" * 63 + "\n", None):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    demo_credentials.deliver(value)
            factory.assert_not_called()

    def test_missing_acknowledgement_fails_closed(self):
        connection = MagicMock()
        connection.__enter__.return_value = connection
        connection.recv.return_value = b""
        with patch.object(socket, "AF_VSOCK", 40, create=True), \
             patch.object(socket, "VMADDR_CID_HOST", 2, create=True), \
             patch.object(socket, "socket", return_value=connection):
            with self.assertRaises(OSError):
                demo_credentials.deliver("a" * 64)


class DemoCredentialLaunchTests(unittest.TestCase):
    def test_reject_live_non_mac_and_redirected_terminal(self):
        for system, mode, tty in (("Darwin", "live", True),
                                  ("Windows", "demo", True),
                                  ("Linux", "demo", True),
                                  ("Darwin", "demo", False)):
            with self.subTest(system=system, mode=mode, tty=tty), \
                 patch.object(setup.platform, "system", return_value=system), \
                 patch.object(setup.platform, "machine", return_value="x86_64"), \
                 patch.object(setup.sys.stdin, "isatty", return_value=tty), \
                 patch.object(setup.sys.stdout, "isatty", return_value=tty), \
                 patch.object(setup.subprocess, "run") as run:
                with self.assertRaises(ValueError):
                    setup.launch(None, False, Path("unused"), mode,
                                 show_demo_credentials=True)
                run.assert_not_called()

    @unittest.skipUnless(hasattr(__import__("os"), "getuid"), "POSIX file permissions")
    def test_mac_explicit_helper_argument_and_existing_media_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            location = root / "installed"
            location.mkdir(mode=0o700)
            helper = root / "native-macos-vm"
            helper.touch()
            files = [location / name for name in ("kernel", "initrd", "disk.raw")]
            for file in files:
                file.write_bytes(b"fixture")
                file.chmod(0o600)
            with patch.object(setup.platform, "system", return_value="Darwin"), \
                 patch.object(setup.platform, "machine", return_value="x86_64"), \
                 patch.object(setup.sys.stdin, "isatty", return_value=True), \
                 patch.object(setup.sys.stdout, "isatty", return_value=True), \
                 patch.object(setup.subprocess, "run") as run:
                setup.launch(location, False, helper)
                run.assert_called_once_with([str(helper), *map(str, files), "demo"], check=True)
                run.reset_mock()
                setup.launch(location, False, helper, show_demo_credentials=True)
                run.assert_called_once_with(
                    [str(helper), *map(str, files), "demo", "show-demo-credentials"], check=True)
            self.assertTrue(all(file.read_bytes() == b"fixture" for file in files))
