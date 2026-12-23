"""Collector regression: synthetic files and response fixtures, no real LAN access."""
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from deploy.local import network_watch as watch, passive_router


@unittest.skipUnless(os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "POSIX collector")
class WatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.eve = self.root / "eve.json"
        self.state = self.root / "state"
        self.net = passive_router.subnet("192.168.20.0/24")
        self.send = Mock(return_value={"added": 1, "unique": 1, "skipped": 0})
        self.row = {"timestamp":datetime.now(UTC).isoformat(),"event_type":"dns",
                    "src_ip":"192.168.20.10","dest_ip":"8.8.8.8",
                    "dns":{"rcode":"NXDOMAIN","rrname":"private.example"},"payload":"private"}

    def poll(self, path, **kwargs):
        return watch.poll(self.eve, "suricata", self.net, "sensor", "eth1", path, "binding", self.send, **kwargs)

    def test_partial_append_and_restart(self):
        line = json.dumps(self.row).encode()
        self.eve.write_bytes(line + b"\n" + line[:20])
        with watch.locked_state(self.state) as path:
            self.poll(path)
            first = watch.load_state(path, "binding")
            self.assertEqual(first["offset"], len(line)+1)
            report = self.send.call_args.args[0]
            self.assertNotIn("private", report["content"])
            self.assertNotIn("8.8.8.8", report["content"])
            self.assertIsNone(self.poll(path))
        with self.eve.open("ab") as stream:
            stream.write(line[20:] + b"\n")
        with watch.locked_state(self.state) as path:
            self.poll(path)
            self.assertEqual(watch.load_state(path,"binding")["offset"], 2*(len(line)+1))
            self.assertEqual(self.send.call_count,2)
            with self.assertRaises(ValueError):
                watch.load_state(path,"other")

    def test_failed_send_keeps_checkpoint_and_rotation_stops(self):
        self.eve.write_text(json.dumps(self.row) + "\n")
        with watch.locked_state(self.state) as path:
            self.send.side_effect = OSError("unavailable")
            with self.assertRaises(OSError):
                self.poll(path)
            self.assertFalse(path.exists())
            self.send.side_effect = None
            self.poll(path)
            previous = path.read_bytes()
            self.eve.rename(self.root / "eve.old")
            self.eve.write_text(json.dumps(self.row) + "\n")
            with self.assertRaises(ValueError):
                self.poll(path)
            self.assertEqual(previous,path.read_bytes())

    def test_tail_and_truncate(self):
        line = json.dumps(self.row) + "\n"
        self.eve.write_text(line)
        with watch.locked_state(self.state) as path:
            self.assertIsNone(self.poll(path,start_at_end=True))
            self.send.assert_not_called()
            with self.eve.open("a") as stream:
                stream.write(line)
            self.poll(path,start_at_end=True)
            self.eve.write_text(line)
            with self.assertRaises(ValueError):
                self.poll(path)

    def test_dhcp_snapshot_unchanged_and_private(self):
        self.eve.write_text("0 aa:bb:cc:dd:ee:ff 192.168.20.5 host-secret client-secret\n")
        with watch.locked_state(self.state) as path:
            def poll():
                return watch.poll(self.eve, "dhcp", self.net, "router", "lan", path, "lease", self.send)
            poll()
            self.assertIsNone(poll())
            self.assertEqual(self.send.call_count,1)
            payload = self.send.call_args.args[0]["content"]
            self.assertNotIn("secret",payload)
            self.assertNotIn("aa:bb",payload)
            self.assertEqual(json.loads(payload)[0]["ip"],"192.168.20.5")

    def test_symlink_and_single_writer(self):
        self.eve.write_text("")
        other = self.root/"link"
        other.symlink_to(self.eve)
        with self.assertRaises(OSError):
            with watch.regular(other):
                pass
        with watch.locked_state(self.state):
            with self.assertRaises(BlockingIOError):
                with watch.locked_state(self.state):
                    pass


if __name__ == "__main__":
    unittest.main()
