"""Local registration tests: all identities and keys are disposable."""
import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deploy.local import enrollment, wazuh

def token(name="fresh", id="001", ip="any"):
    return base64.b64encode(f"{id} {name} {ip} {'a' * 64}".encode()).decode()


class RegistrationTests(unittest.TestCase):
    def test_invalid_names_and_keys(self):
        for name in ("", "Upper", "a;ls", "a/b", "a" * 64):
            with self.assertRaises(ValueError):
                enrollment.validate_name(name)
        for key in ("bad", token(id="000"), token(name="UPPER"), "a" * 2048):
            with self.assertRaises(ValueError):
                enrollment.decode_key(key)
        self.assertEqual(enrollment.decode_key(token())[:3], ("001", "fresh", "any"))

    def test_registration_only_exports_matching_new_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            stack = Path(tmp) / "managed"
            with patch.object(wazuh, "check_local_docker"), \
                 patch.object(wazuh, "validated_home", return_value=stack), \
                 patch.object(wazuh, "check_enrollment_daemon"), \
                 patch.object(enrollment, "manager_call", side_effect=[
                     "No agents available", "added",
                     " ID: 001, Name: fresh, IP: any, Never connected",
                     "Agent key information:\n" + token(),
                 ]) as call:
                with self.assertRaises(ValueError):
                    enrollment.register("fresh", False)
                call.assert_not_called()
                path = enrollment.register("fresh", True)
                self.assertEqual(path.read_text(), token() + "\n")
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
                with self.assertRaises(ValueError):
                    enrollment.register("fresh", True)
                self.assertEqual(call.call_count, 4)
                self.assertNotIn(token(), repr(call.call_args_list))

    def test_remote_registration_uses_and_checks_exact_ip(self):
        with tempfile.TemporaryDirectory() as tmp:
            stack = Path(tmp) / "managed"
            with patch.object(wazuh, "check_local_docker"), \
                 patch.object(wazuh, "validated_home", return_value=stack), \
                 patch.object(wazuh, "check_enrollment_daemon"), \
                 patch.object(enrollment.lab_network, "verify_registration") as verify, \
                 patch.object(enrollment, "manager_call", side_effect=[
                     "No agents available", "added",
                     "ID: 001, Name: fresh, IP: 192.168.56.11, Never connected",
                     token(ip="192.168.56.11/32"),
                 ]) as call:
                output = enrollment.register("fresh", True, agent_ip="192.168.56.11")
                verify.assert_called_once_with(stack, "192.168.56.11")
                self.assertIn("192.168.56.11", call.call_args_list[1].args)
                self.assertEqual(enrollment.decode_key(output.read_text().strip())[2], "192.168.56.11/32")

    def test_existing_identity_and_mismatched_key_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            stack = Path(tmp) / "managed"
            with patch.object(wazuh, "check_local_docker"), \
                 patch.object(wazuh, "validated_home", return_value=stack), \
                 patch.object(wazuh, "check_enrollment_daemon"), \
                 patch.object(enrollment, "manager_call", return_value=" ID: 001, Name: Fresh, IP: any") as call:
                with self.assertRaisesRegex(ValueError, "already exists"):
                    enrollment.register("fresh", True)
                self.assertEqual(call.call_count, 1)
                self.assertFalse((stack.parent / "enrollment/fresh.key").exists())
                call.side_effect = ["No agents available", "", "ID: 001, Name: fresh, IP: any, Never connected", token(name="wrong")]
                with self.assertRaisesRegex(ValueError, "no unique matching key"):
                    enrollment.register("fresh", True)
                self.assertFalse((stack.parent / "enrollment/fresh.key").exists())


if __name__ == "__main__":
    unittest.main()
