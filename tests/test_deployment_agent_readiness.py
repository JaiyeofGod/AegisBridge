"""Readiness watches local manager identity only, using disposable responses."""
import unittest
from pathlib import Path
from unittest.mock import patch
from deploy.local import enrollment, wazuh


class ReadinessTests(unittest.TestCase):
    def test_exact_identity_and_unknown_status(self):
        line = "ID: 001, Name: fresh, IP: any, "
        self.assertEqual(enrollment.observed_status(line + "Active", "fresh", "001"), "active")
        self.assertEqual(enrollment.observed_status(line + "New vendor state", "fresh", "001"), "unknown")
        for bad in ("", line + "Active\nID: 002, Name: fresh, IP: any, Active", line.replace("fresh", "wrong") + "Active"):
            with self.assertRaises(ValueError):
                enrollment.observed_status(bad, "fresh", "001")

    def test_wait_never_registers_or_changes_agent(self):
        line = "ID: 001, Name: fresh, IP: any, "
        with patch.object(wazuh, "check_local_docker"), patch.object(wazuh, "validated_home", return_value=Path("/managed")), \
             patch.object(enrollment, "manager_call", side_effect=[line + "Never connected", line + "Active"]) as call, \
             patch.object(enrollment.time, "sleep"):
            self.assertTrue(enrollment.wait_active("fresh", "001", 10))
            self.assertEqual(call.call_count, 2)
            self.assertTrue(all(c.args[1:] == ("/var/ossec/bin/agent_control", "-l") for c in call.call_args_list))

    def test_timeout_and_invalid_identity(self):
        with patch.object(wazuh, "check_local_docker"), patch.object(wazuh, "validated_home", return_value=Path("/managed")), \
             patch.object(enrollment, "manager_call", return_value="ID: 001, Name: fresh, IP: any, Disconnected") as call:
            self.assertFalse(enrollment.wait_active("fresh", "001", 0))
            for agent_id, seconds in (("000", 0), ("1;ls", 0), ("001", 301)):
                with self.assertRaises(ValueError):
                    enrollment.wait_active("fresh", agent_id, seconds)
            self.assertEqual(call.call_count, 1)
