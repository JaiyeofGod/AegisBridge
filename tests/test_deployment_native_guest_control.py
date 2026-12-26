import os
import tempfile
import unittest
from pathlib import Path

from deploy.native.guest_control import clean_boot_locks


@unittest.skipUnless(os.name == "posix", "Guest disk recovery uses POSIX filesystem semantics")
class GuestRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name) / "live-state"
        self.state.mkdir(mode=0o700)
        self.pg = self.state / "postgres"
        self.pg.mkdir(mode=0o700)
        self.pid = self.pg / "postmaster.pid"
        self.socket_lock = self.state / ".s.PGSQL.15432.lock"
        self.wal = self.pg / "wal-test"
        self.wal.write_bytes(b"keep me")
        for lock in (self.pid, self.socket_lock):
            lock.write_text(f"235\n{self.pg}\n1798315229\n15432\n")

    def test_boot_recovery_preserves_database(self):
        clean_boot_locks(self.state, os.getuid())
        self.assertFalse(self.pid.exists())
        self.assertFalse(self.socket_lock.exists())
        self.assertEqual(self.wal.read_bytes(), b"keep me")
        clean_boot_locks(self.state, os.getuid())

    def test_bad_lock_fails_without_removing_either(self):
        self.socket_lock.write_text("unexpected")
        with self.assertRaises(ValueError):
            clean_boot_locks(self.state, os.getuid())
        self.assertTrue(self.pid.exists())
        self.assertTrue(self.socket_lock.exists())

    def test_symlink_lock_rejected(self):
        self.pid.unlink()
        self.pid.symlink_to(self.wal)
        with self.assertRaises(ValueError):
            clean_boot_locks(self.state, os.getuid())
        self.assertEqual(self.wal.read_bytes(), b"keep me")


@unittest.skipUnless(os.name == "posix", "Guest recovery files require POSIX permissions")
class RecoveryHandoffTests(unittest.TestCase):
    def test_host_ack_required_before_account_activation(self):
        from unittest.mock import patch
        from deploy.native.live import account_change
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp)
            with patch("deploy.native.demo_credentials.deliver", side_effect=OSError), patch(
                    "deploy.native.live.account_command") as change:
                with self.assertRaises(OSError):
                    account_change("python", {}, state, state, "setup", {"password": "fixture"}, host_recovery=True)
                change.assert_not_called()
            with patch("deploy.native.demo_credentials.deliver") as deliver, patch(
                    "deploy.native.live.account_command") as change:
                candidate = account_change("python", {}, state, state, "reset", {"password": "fixture"}, host_recovery=True)
                self.assertEqual(candidate.stat().st_mode & 0o777, 0o600)
                deliver.assert_called_once_with(candidate.read_text().strip())
                self.assertEqual(change.call_args.args[-1]["new_key"], candidate.read_text().strip())
