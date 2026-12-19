"""Isolated lab network tests; no real interfaces or ports are modified."""
import unittest
from unittest.mock import patch
from deploy.local import lab_network as lab, wazuh

SOURCE = 'services:\n  wazuh.manager:\n    ports:\n' + lab.LOOPBACK + '\n  wazuh.dashboard:\n    ports:\n      - "127.0.0.1:8443:5601"\n'


class LabNetworkTests(unittest.TestCase):
    def fake_ip(self, *args):
        if args == ("-4", "address", "show"):
            return [{"ifname": "enp0s8", "flags": ["UP"], "addr_info": [
                {"local": "192.168.56.10", "scope": "global", "prefixlen": 24}]}]
        if args[-2:] == ("show", "default"):
            return [{"dev": "enp0s3"}]
        if args[:2] == ("-4", "route"):
            return [{"dev": "enp0s8", "prefsrc": "192.168.56.10"}]
        raise AssertionError(args)

    def test_only_explicit_private_binding_added_and_reverted(self):
        modified = lab.update_binding(SOURCE, "192.168.56.10")
        self.assertIn(lab.LOOPBACK, modified)
        self.assertIn('192.168.56.10:1514:1514', modified)
        self.assertIn('127.0.0.1:8443:5601', modified)
        self.assertEqual(lab.binding(modified), "192.168.56.10")
        self.assertEqual(lab.update_binding(modified, None), SOURCE)
        self.assertEqual(lab.update_binding(modified, "192.168.56.10"), modified)
        for bad in ("0.0.0.0", "127.0.0.1", "169.254.1.2", "8.8.8.8", "192.168.1.1/24"):
            with self.assertRaises(ValueError):
                lab.update_binding(SOURCE, bad)
        with self.assertRaises(ValueError):
            lab.update_binding(modified, "192.168.56.99")
        with self.assertRaises(ValueError):
            lab.binding(SOURCE + '      - "0.0.0.0:1514:1514"')

    def test_requires_direct_isolated_adapter_and_unique_peer(self):
        with patch.object(lab, "ip_json", side_effect=self.fake_ip):
            self.assertEqual(lab.peer_on_subnet("192.168.56.10", "192.168.56.11"), "enp0s8")
            lab.verify_endpoint("192.168.56.11", "192.168.56.10")
            for bad in ("192.168.57.11", "192.168.56.10", "192.168.56.0", "192.168.56.255"):
                with self.assertRaises(ValueError):
                    lab.peer_on_subnet("192.168.56.10", bad)
        def default_route(*args):
            if args[-2:] == ("show", "default"):
                return [{"dev": "enp0s8"}]
            return self.fake_ip(*args)
        with patch.object(lab, "ip_json", side_effect=default_route):
            with self.assertRaisesRegex(ValueError, "default route"):
                lab.isolated_interface("192.168.56.10")

    def test_no_apply_or_isolation_confirmation_never_acts(self):
        with patch.object(wazuh, "check_local_docker") as docker:
            for approved, isolated in ((False, True), (True, False)):
                with self.assertRaises(ValueError):
                    lab.set_binding("192.168.56.10", approved, isolated)
            docker.assert_not_called()
