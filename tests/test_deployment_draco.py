"""Verify bundled upstream Draco bytes and the local-only scene configuration."""

import hashlib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "apps/web"
DECODER = WEB / "public/scenes/spline-runtime"


class LocalDracoTests(unittest.TestCase):
    def test_verified_decoder_bytes(self):
        expected = {
            "draco_decoder.js": "1933a3936bd669b57f2b4d15cc7675b41df5c16038b3a315c0eeb59dd784b74d",
            "draco_wasm_wrapper.js": "3c88a5f378f7895334756a9191c74e7785404224dad74c23293a9644d0963685",
            "draco_decoder.wasm": "2626c058d5cb8badfa673ac9c917823eea3f465a282183c898eb7d054581c324",
        }
        for name, digest in expected.items():
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((DECODER / name).read_bytes()).hexdigest(), digest)
        self.assertTrue((DECODER / "draco_decoder.wasm").read_bytes().startswith(b"\x00asm"))
        self.assertIn("Apache License", (DECODER / "LICENSE").read_text())

    def test_local_runtime_path_and_strict_csp(self):
        source = WEB / "src/features/signin"
        self.assertIn('SPLINE_WASM_PATH = "/scenes/spline-runtime"', (source / "spline.ts").read_text())
        self.assertIn("wasmPath: SPLINE_WASM_PATH", (source / "SignInSplineScene.tsx").read_text())
        nginx = (ROOT / "deploy/local/default.conf").read_text()
        self.assertIn("connect-src 'self';", nginx)
        self.assertIn("location ^~ /scenes/ { try_files $uri =404; }", nginx)

    def test_local_poster_bytes(self):
        poster = WEB / "public/scenes/aegisbridge-signin-poster.webp"
        self.assertEqual(hashlib.sha256(poster.read_bytes()).hexdigest(),
                         "3226b1fc943e1ac39ce0db9d9c7241598d94168b369347c971e745531695fb56")

    def test_compatible_scene_export(self):
        scene = WEB / "public/scenes/aegisbridge-signin.splinecode"
        self.assertEqual(hashlib.sha256(scene.read_bytes()).hexdigest(),
                         "a19f6b0a61d58843237b9b34130ca32b4b09844e86ba91138128a999a8fcc08b")

    def test_local_orbit_preview_bytes(self):
        sprite = WEB / "public/scenes/aegisbridge-signin-orbit.webp"
        self.assertEqual(hashlib.sha256(sprite.read_bytes()).hexdigest(),
                         "ee23d2088e32f07622e1b781766e17cabf34cb33c12cfc048f8d34cea4ee589c")
        self.assertLess(sprite.stat().st_size, 512 * 1024)
