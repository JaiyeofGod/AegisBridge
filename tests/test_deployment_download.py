"""Pinned downloads use disposable fixture bytes, never an endpoint key or installer."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deploy.local import agent


class DownloadTests(unittest.TestCase):
    def test_exact_urls_and_checksum(self):
        name = agent.package_names("Linux", "amd64")[0]
        self.assertEqual(agent.package_urls(name), (
            agent.VENDOR + "apt/pool/main/w/wazuh-agent/" + name,
            agent.VENDOR + "checksums/wazuh/4.14.12/" + name + ".sha512"))
        for bad in ("../" + name, "https://example.test/x", name.replace("4.14.12", "4.14.8")):
            with self.assertRaises(ValueError):
                agent.package_urls(bad)
        digest = "a" * 128
        self.assertEqual(agent.checksum_digest(digest + "  " + name + "\n", name), digest)
        for bad in (digest + "  other", digest + "  " + name + "\n" + digest, "bad"):
            with self.assertRaises(ValueError):
                agent.checksum_digest(bad, name)

    def test_verified_download_and_bad_digest(self):
        name = agent.package_names("Darwin", "arm64")[0]
        data = b"disposable package"
        digest = hashlib.sha512(data).hexdigest()
        for expected in (digest, "0" * 128):
            with tempfile.TemporaryDirectory() as folder:
                def download(url, path, limit):
                    path.write_bytes((expected + "  " + name + "\n").encode() if url.endswith(".sha512") else data)
                    self.assertTrue(url.startswith(agent.VENDOR))
                with patch.object(agent, "vendor_download", side_effect=download):
                    if expected == digest:
                        package, actual = agent.download_package(Path(folder), name)
                        self.assertEqual(package.read_bytes(), data)
                        self.assertEqual(actual, digest)
                    else:
                        with self.assertRaisesRegex(ValueError, "checksum"):
                            agent.download_package(Path(folder), name)

    def test_no_download_without_approval_or_for_existing_agent(self):
        with patch.object(agent, "elevated", return_value=True), patch.object(agent, "existing_agent", return_value=True), patch.object(agent, "download_package") as download:
            for approved in (True, False):
                with self.assertRaises(ValueError):
                    agent.install_downloaded("Linux", "amd64", approved)
            download.assert_not_called()
