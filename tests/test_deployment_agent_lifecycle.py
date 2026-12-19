"""No real device operation; manager results and keys are disposable."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from deploy.local import enrollment, wazuh


@unittest.skipUnless(os.name == "posix", "local manager requires POSIX locking")
class LifecycleTests(unittest.TestCase):
    row = "ID: 001, Name: fresh, IP: any, Active"
    root_row = "ID: 000, Name: wazuh.manager (server), IP: 127.0.0.1, Active/Local"

    def test_revocation_is_exact_confirmed_and_blocks_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "managed"
            with patch.object(wazuh, "check_local_docker"), patch.object(wazuh, "validated_home", return_value=home), \
                 patch.object(enrollment, "manager_call", side_effect=[self.row, self.root_row + "\n" + self.row, "removed", "** No agent available. You need to add one first.", self.root_row]) as call:
                with self.assertRaises(ValueError):
                    enrollment.revoke("fresh", "001", "lost", False)
                call.assert_not_called()
                enrollment.revoke("fresh", "001", "lost", True)
                self.assertEqual(call.call_args_list[2].args[1:], ("/var/ossec/bin/manage_agents", "-r", "001"))
                self.assertEqual(enrollment.lifecycle_records(home)[0]["state"], "revoked")
                self.assertEqual((home.parent / "enrollment/retired-001.json").stat().st_mode & 0o777, 0o600)
                with self.assertRaises(ValueError):
                    enrollment.register("fresh", True)
                with patch.object(enrollment, "_register", return_value=Path("key")) as register:
                    self.assertEqual(enrollment.replace_agent("fresh", "001", "fresh-new", True), Path("key"))
                    register.assert_called_once_with("fresh-new", True, agent_ip=None, stack=home)

    def test_mismatch_and_interrupted_revocation(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "managed"
            with patch.object(wazuh, "check_local_docker"), patch.object(wazuh, "validated_home", return_value=home), \
                 patch.object(enrollment, "manager_call", return_value=self.row.replace("fresh", "other")) as call:
                with self.assertRaises(ValueError):
                    enrollment.revoke("fresh", "001", "retired", True)
                self.assertEqual(len(enrollment.lifecycle_records(home)), 0)
                call.side_effect = [self.row, self.root_row + "\n" + self.row, OSError("disposable")]
                with self.assertRaises(OSError):
                    enrollment.revoke("fresh", "001", "replacement", True)
                self.assertEqual(enrollment.lifecycle_records(home)[0]["state"], "pending")
                with self.assertRaises(ValueError):
                    enrollment.replace_agent("fresh", "001", "new", True)
