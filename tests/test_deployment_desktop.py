"""Check the bundled launcher cannot point at a hosted origin."""
import json
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class LocalPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.resources = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "a":
            self.links.append(values.get("href"))
        for attr in ("src", "srcset", "action"):
            if attr in values:
                self.resources.append(values[attr])
        if tag in ("script", "link", "iframe", "object", "embed"):
            self.resources.append(tag)


class DesktopPreviewTests(unittest.TestCase):
    def test_bundled_page_only_links_to_local_workspaces(self):
        config = json.loads((ROOT / "desktop/tauri.conf.json").read_text())
        page = LocalPage()
        page.feed((ROOT / "desktop" / config["build"]["frontendDist"] / "index.html").read_text())
        self.assertEqual(set(page.links), {"http://127.0.0.1:8787", "http://127.0.0.1:8788"})
        self.assertFalse(page.resources)
        self.assertEqual(config["app"]["security"]["capabilities"], [])
        self.assertEqual(config["bundle"]["windows"]["webviewInstallMode"]["type"], "offlineInstaller")

    def test_no_hosted_origin_build_override(self):
        source = (ROOT / "desktop/src/main.rs").read_text()
        self.assertNotIn("AEGIS_WEB_ORIGIN", source)
        self.assertIn(".on_navigation(local_navigation)", source)
        self.assertIn("NewWindowResponse::Deny", source)


if __name__ == "__main__":
    unittest.main()
