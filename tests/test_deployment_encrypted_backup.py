import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from deploy.local import encrypted_backup as enc, offline_bundle as bundle


@unittest.skipUnless(shutil.which("openssl"), "OpenSSL needed for authenticated envelope fixture")
class BackupEnvelopeTests(unittest.TestCase):
    def test_authenticated_round_trip_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, target = root / "backup", root / "restored"
            source.mkdir(mode=0o700)
            for name in ("workspace.env", "db.tar", "objects.tar"):
                (source / name).write_bytes(("disposable-" + name).encode())
            data = {"format": 1, "mode": "demo", "files": {
                p.name: bundle.sha512(p) for p in source.iterdir()}}
            (source / "backup.json").write_text(json.dumps(data))
            digest = bundle.sha512(source / "backup.json")
            cert, key = root / "cert.pem", root / "key.pem"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=Disposable",
                            "-days", "1", "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
            pin = enc.cert_pin(cert)
            encrypted = root / "backup.cms"
            enc.seal(source, encrypted, digest, cert, pin, cap=100_000)
            self.assertNotIn(b"disposable-workspace.env", encrypted.read_bytes())
            with self.assertRaises(ValueError):
                enc.open_backup(encrypted, target, digest, cert, "0"*64, key, cap=100_000)
            enc.open_backup(encrypted, target, digest, cert, pin, key, cap=100_000)
            self.assertEqual((target / "workspace.env").read_bytes(), (source / "workspace.env").read_bytes())
            self.assertTrue(source.exists())
            tampered = root / "tampered.cms"
            raw = bytearray(encrypted.read_bytes())
            raw[len(raw)//2] ^= 1
            tampered.write_bytes(raw)
            rejected = root / "rejected"
            with self.assertRaises(ValueError):
                enc.open_backup(tampered, rejected, digest, cert, pin, key, cap=100_000)
            self.assertFalse(rejected.exists())

    def test_path_allowlist(self):
        for name in ("../workspace.env", "/db.tar", "recovery/../../db.tar", "x/objects.tar", "backup.json/extra"):
            self.assertFalse(enc.allowed(name))


if __name__ == "__main__":
    unittest.main()
