import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import platform
import tempfile
import unittest

from deploy.native import desktop_acceptance, macos_dmg, media, release, release_manifest


class NativePublicationTests(unittest.TestCase):
    def fixture(self, root):
        host = root / "host"
        host.mkdir()
        for name in macos_dmg.HOST:
            (host / name).write_bytes(name.encode())
        runtime = root / "runtime.tar"
        runtime.write_bytes(b"synthetic runtime")
        parts = root / "parts"
        revision = "a" * 40
        pin = media.split(runtime, parts, "macos/arm64", revision, 5)
        payload = root / "payload"
        macos_dmg.payload(host, parts, pin, "macos/arm64", revision, payload)
        archive = root / "integrated.zip"
        release.package(parts, pin, "macos/arm64", revision, archive, root / "verified", host, True)
        return payload, archive

    def test_disk_image_payload_matches_exact_integrated_archive(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            payload, archive = self.fixture(root)
            # NTFS does not represent UNIX executable mode; check byte parity on all hosts.
            macos_dmg.check_tree(payload, archive)
            (payload / "media/runtime-000.part").write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                macos_dmg.check_tree(payload, archive)

    def test_disk_image_payload_rejects_unexpected_executable(self):
        with tempfile.TemporaryDirectory() as d:
            payload, archive = self.fixture(Path(d))
            (payload / "unexpected").write_bytes(b"fixture")
            with self.assertRaises(ValueError):
                macos_dmg.check_tree(payload, archive)

    @unittest.skipUnless(platform.system() == "Darwin", "hdiutil requires macOS")
    def test_native_read_only_disk_image_mount(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            payload, archive = self.fixture(root)
            image = root / "fixture.dmg"
            macos_dmg.create_image(payload, image)
            with macos_dmg.mounted(image) as volume:
                macos_dmg.check_tree(volume, archive)

    def test_production_inventory_requires_both_stapled_image_slots(self):
        self.assertTrue({"macos-arm64.dmg", "macos-amd64.dmg",
                         "macos-arm64.dmg.sha512", "macos-amd64.dmg.sha512"} <= release_manifest.PRODUCTION_ASSETS)
        self.assertFalse(release_manifest.MACOS_IMAGES & release_manifest.ASSETS)

    def test_desktop_acceptance_requires_fresh_exact_linked_alert_and_polls(self):
        now = datetime.now(timezone.utc)
        since = now - timedelta(minutes=1)
        fresh = now.isoformat()
        polls = [{"source": kind, "last_success_at": fresh, "state": "completed"}
                 for kind in ("wazuh", "agents", "findings")]
        alert = {"wazuh_alert_id": "fixture-alert", "source_agent_name": "fixture-agent",
                 "data_origin": "wazuh", "source_of_record": "wazuh", "stored_scope": "selected_metadata",
                 "observed_at": fresh, "source_fetched_at": fresh, "asset_id": "AST-fixture"}
        asset = {"id": "AST-fixture", "hostname": "fixture-agent",
                 "telemetry_status": "active", "telemetry_observed_at": fresh}
        def check(p=polls, a=alert, e=asset):
            return desktop_acceptance.evidence(p, {"items": [a]}, {"items": [e]},
                                               "fixture-alert", "fixture-agent", since, now)
        self.assertTrue(check())
        self.assertFalse(check(p=polls[:-1]))
        stale = copy.deepcopy(polls)
        stale[0]["last_success_at"] = (since - timedelta(seconds=1)).isoformat()
        self.assertFalse(check(p=stale))
        self.assertFalse(check(a={**alert, "asset_id": "wrong"}))
        self.assertFalse(check(a={**alert, "data_origin": "demo"}))
        self.assertFalse(check(e={**asset, "telemetry_status": "disconnected"}))


if __name__ == "__main__":
    unittest.main()
