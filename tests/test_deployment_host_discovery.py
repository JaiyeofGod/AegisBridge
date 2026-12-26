import unittest
from unittest.mock import Mock
from types import SimpleNamespace
from deploy.local.host_discovery import collect


class HostDiscoveryTests(unittest.TestCase):
    def test_mac_scope_and_interface(self):
        run = Mock(return_value=SimpleNamespace(stdout="? (192.168.1.7) at a:b:c:d:e:f on en0\n? (192.168.1.8) at a:b:c:d:e:f on en1\n? (8.8.8.8) at a:b:c:d:e:f on en0"))
        rows = collect("en0", "192.168.1.0/24", "Darwin", run)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["mac_address"], "0a:0b:0c:0d:0e:0f")
        self.assertEqual(run.call_args.args[0], ["/usr/sbin/arp", "-an"])

    def test_windows_numeric_interface_and_linux(self):
        run = Mock(return_value=SimpleNamespace(stdout='{"IPAddress":"10.0.0.2","LinkLayerAddress":"02-01-02-03-04-05","State":5}'))
        self.assertEqual(collect("12", "10.0.0.0/24", "Windows", run)[0]["state"], "REACHABLE")
        run.return_value.stdout = '[{"dst":"10.0.0.2","dev":"eth0","lladdr":"02:01:02:03:04:05","state":["STALE"]}]'
        self.assertEqual(len(collect("eth0", "10.0.0.0/24", "Linux", run)), 1)
        with self.assertRaises(ValueError):
            collect("eth0", "8.8.8.0/24", "Linux", run)
