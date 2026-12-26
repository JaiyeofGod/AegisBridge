"""Generate a complete development release catalog and verify owner signatures.

This is a byte-integrity gate, not an OS installer signature or physical test.
No publication or signing-key generation is performed by CI.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

from deploy.native.media import digest, regular, unique_pairs

TARGETS = ("linux-amd64", "linux-arm64", "windows-amd64", "windows-arm64",
           "macos-amd64", "macos-arm64")
HOSTS = ("ubuntu-latest", "ubuntu-24.04-arm", "windows-latest", "windows-11-arm", "macos-latest", "macos-15-intel")
ZIPS = {x + ".zip" for x in TARGETS} | {"setup-" + x + ".zip" for x in HOSTS}
ASSETS = ZIPS | {x + ".sha512" for x in ZIPS}
VENDOR_ZIPS = {"wazuh-linux-amd64.zip", "wazuh-linux-arm64.zip"}
MACOS_IMAGES = {"macos-amd64.dmg", "macos-arm64.dmg"}
PRODUCTION_EXTRA = VENDOR_ZIPS | MACOS_IMAGES
PRODUCTION_ASSETS = ASSETS | PRODUCTION_EXTRA | {x + ".sha512" for x in PRODUCTION_EXTRA}
CATALOG = "native-release.json"
SIGNATURE = "native-release.sig"


def inventory(directory, kind="development-preview"):
    files = {}
    assets = PRODUCTION_ASSETS if kind == "production" else ASSETS
    for name in sorted(assets):
        path = directory / name
        regular(path)
        files[name] = {"size": path.stat().st_size, "sha512": digest(path)}
    for name in (ZIPS | PRODUCTION_EXTRA if kind == "production" else ZIPS):
        if (directory / (name + ".sha512")).read_text(encoding="ascii").strip() != files[name]["sha512"]:
            raise ValueError("Asset checksum mismatch")
        if not 0 < files[name]["size"] < 2 * 1024 ** 3:
            raise ValueError("Invalid release asset size")
    return files


def catalog(directory, revision, kind="development-preview"):
    if kind not in {"development-preview", "production"}:
        raise ValueError("Unsupported release kind")
    if not re.fullmatch(r"[0-9a-f]{40}", revision) or {p.name for p in directory.iterdir()} != (PRODUCTION_ASSETS if kind == "production" else ASSETS):
        raise ValueError("Invalid release revision or asset set")
    data = {"schema": 1, "kind": kind, "revision": revision, "files": inventory(directory, kind)}
    raw = (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode()
    with (directory / CATALOG).open("xb") as handle:
        handle.write(raw)
    return hashlib.sha512(raw).hexdigest()


def verify(directory, revision, key=None, fingerprint=None, kind="development-preview"):
    if kind not in {"development-preview", "production"} or (kind == "production" and key is None):
        raise ValueError("Production requires independently trusted owner signature")
    expected = (PRODUCTION_ASSETS if kind == "production" else ASSETS) | {CATALOG}
    if key is not None:
        expected.add(SIGNATURE)
    if {p.name for p in directory.iterdir()} != expected:
        raise ValueError("Unexpected release assets")
    path = directory / CATALOG
    regular(path)
    with path.open("rb") as handle:
        raw = handle.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("Oversized release catalog")
    data = json.loads(raw, object_pairs_hook=unique_pairs)
    if (not re.fullmatch(r"[0-9a-f]{40}", revision) or data !=
            {"schema": 1, "kind": kind, "revision": revision, "files": inventory(directory, kind)}):
        raise ValueError("Release catalog verification failed")
    if key is not None:
        if key.resolve().is_relative_to(directory.resolve()):
            raise ValueError("Use an independently trusted release public key")
        verify_signature(path, directory / SIGNATURE, key, fingerprint)
    return hashlib.sha512(raw).hexdigest()



def verify_signature(path, signature, key, fingerprint):
    der = subprocess.check_output(["openssl", "pkey", "-pubin", "-in", str(key), "-outform", "DER"], timeout=30)
    # Ed25519 SPKI, matching the existing offline release signing format.
    if (len(der) != 44 or not der.startswith(bytes.fromhex("302a300506032b6570032100"))
            or hashlib.sha256(der).hexdigest() != fingerprint):
        raise ValueError("Untrusted release public key")
    regular(signature)
    if signature.stat().st_size != 64:
        raise ValueError("Invalid release signature length")
    subprocess.run(["openssl", "pkeyutl", "-verify", "-rawin", "-pubin", "-inkey",
                    str(key), "-in", str(path), "-sigfile", str(signature)],
                   check=True, timeout=30, stdout=subprocess.DEVNULL)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("catalog", "verify"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--public-key", type=Path)
    parser.add_argument("--fingerprint")
    parser.add_argument("--kind", choices=("development-preview", "production"), default="development-preview")
    args = parser.parse_args()
    try:
        if args.action == "catalog":
            print(catalog(args.directory, args.revision, args.kind))
        else:
            if bool(args.public_key) != bool(args.fingerprint):
                raise ValueError("Independent key and fingerprint required together")
            print(verify(args.directory, args.revision, args.public_key, args.fingerprint, args.kind))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        parser.exit(1, "Native release verification failed.\n")


if __name__ == "__main__":
    main()
