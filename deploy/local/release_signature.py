"""Sign and verify prepared offline release catalogs with an independent Ed25519 trust anchor.

No key generation, download, installation or workspace access. Use a trusted
OpenSSL installation; an encrypted private key may prompt locally.
"""
import argparse
import hashlib
import os
import re
import subprocess
import tempfile
from pathlib import Path

from deploy.local import offline_bundle as bundle, release_media, runtime_setup

SIG = "release.sig"
ED25519_SPKI = bytes.fromhex("302a300506032b6570032100")


def openssl(*args):
    return subprocess.run(["openssl", *map(str, args)], check=True, stdout=subprocess.PIPE, timeout=120).stdout


def public_der(path):
    der = openssl("pkey", "-pubin", "-in", path, "-outform", "DER")
    if len(der) != len(ED25519_SPKI) + 32 or not der.startswith(ED25519_SPKI):
        raise ValueError("An Ed25519 public key is required.")
    return der


def fingerprint(path):
    return hashlib.sha256(public_der(path)).hexdigest()


def exact_media(root, data, signed):
    target = data["target"]
    rt = runtime_setup.read_manifest(root / "runtime", data["components"]["runtime"], expected=target)
    expected = {release_media.INDEX, "application/" + bundle.MANIFEST, "application/" + bundle.ARCHIVE,
                "runtime/runtime.json", "installer/" + release_media.TARGETS[target]}
    expected.update("runtime/" + v for v in rt["files"])
    if "wazuh" in data["components"]:
        from deploy.local import offline_wazuh
        expected.update({"wazuh/" + bundle.MANIFEST, "wazuh/" + bundle.ARCHIVE})
        expected.update("wazuh/wazuh-source/" + v for v in offline_wazuh.FILES)
    if signed:
        expected.add(SIG)
    directories = {parent.as_posix() for name in expected for parent in Path(name).parents if parent != Path(".")}
    actual = set()
    for current, dirs, files in os.walk(root, followlinks=False):
        base = Path(current)
        for name in dirs + files:
            p = base / name
            relative = p.relative_to(root).as_posix()
            if p.is_symlink() or getattr(p, "is_junction", lambda: False)():
                raise ValueError("Linked release media is prohibited.")
            if name in dirs:
                if relative not in directories or not p.is_dir():
                    raise ValueError("Unexpected directory in release media.")
            else:
                if relative not in expected or not p.is_file():
                    raise ValueError("Unexpected file in release media.")
                actual.add(relative)
    if actual != expected:
        raise ValueError("Incomplete release tree.")


def catalog_bytes(root):
    path = release_media.regular(root, release_media.INDEX)
    with path.open("rb") as stream:
        raw = stream.read(bundle.MAX_MANIFEST + 1)
    if not raw or len(raw) > bundle.MAX_MANIFEST:
        raise ValueError("Invalid release catalog size.")
    return raw


def external_key(root, path):
    # Never put private or trust keys into distributable media.
    if path.resolve().is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("Key must be a separate local file outside release media.")


def sign(root, trusted_sha512, target, private_key, public_key, trusted_fingerprint):
    root = Path(root)
    private_key, public_key = Path(private_key), Path(public_key)
    external_key(root, private_key)
    external_key(root, public_key)
    if not re.fullmatch(r"[0-9a-f]{64}", trusted_fingerprint) or fingerprint(public_key) != trusted_fingerprint:
        raise ValueError("Signing public-key fingerprint mismatch.")
    raw = catalog_bytes(root)
    if hashlib.sha512(raw).hexdigest() != trusted_sha512:
        raise ValueError("Independent release digest mismatch.")
    data = release_media.read_index(root, trusted_sha512, target)
    release_media.validate_components(root, data, verify_bytes=True)
    exact_media(root, data, signed=False)
    with tempfile.TemporaryDirectory() as tmp:
        msg, sig = Path(tmp) / "catalog", Path(tmp) / "signature"
        msg.write_bytes(raw)
        openssl("pkeyutl", "-sign", "-rawin", "-inkey", private_key, "-in", msg, "-out", sig)
        signature = sig.read_bytes()
        if len(signature) != 64:
            raise ValueError("Invalid Ed25519 signature.")
        # Check the corresponding public key before publishing any signature.
        openssl("pkeyutl", "-verify", "-rawin", "-pubin", "-inkey", public_key, "-in", msg, "-sigfile", sig)
        with (root / SIG).open("xb") as stream:
            stream.write(signature)
    return trusted_sha512


def verify(root, target, public_key, trusted_fingerprint):
    root, public_key = Path(root), Path(public_key)
    external_key(root, public_key)
    if not re.fullmatch(r"[0-9a-f]{64}", trusted_fingerprint) or fingerprint(public_key) != trusted_fingerprint:
        raise ValueError("Trusted public-key fingerprint mismatch.")
    raw = catalog_bytes(root)
    path = release_media.regular(root, SIG)
    with path.open("rb") as stream:
        signature = stream.read(65)
    if len(signature) != 64:
        raise ValueError("Invalid Ed25519 signature.")
    with tempfile.TemporaryDirectory() as tmp:
        msg, sig = Path(tmp) / "catalog", Path(tmp) / "signature"
        msg.write_bytes(raw)
        sig.write_bytes(signature)
        openssl("pkeyutl", "-verify", "-rawin", "-pubin", "-inkey", public_key, "-in", msg, "-sigfile", sig)
    digest = hashlib.sha512(raw).hexdigest()
    data = release_media.read_index(root, digest, target)
    release_media.validate_components(root, data, verify_bytes=True)
    exact_media(root, data, signed=True)
    return digest, data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    key = sub.add_parser("fingerprint")
    key.add_argument("public_key", type=Path)
    for name in ("sign", "verify"):
        action = sub.add_parser(name)
        action.add_argument("directory", type=Path)
        action.add_argument("--target", choices=release_media.TARGETS, required=True)
        action.add_argument("--public-key", type=Path, required=True)
        action.add_argument("--fingerprint", required=True)
        if name == "sign":
            action.add_argument("--private-key", type=Path, required=True)
            action.add_argument("--sha512", required=True)
    args = parser.parse_args()
    try:
        if args.action == "fingerprint":
            print(fingerprint(args.public_key))
        elif args.action == "sign":
            print("Signed release manifest SHA-512:", sign(args.directory, args.sha512, args.target,
                  args.private_key, args.public_key, args.fingerprint))
        else:
            digest, data = verify(args.directory, args.target, args.public_key, args.fingerprint)
            print("Verified signed release:", data["version"], data["target"], data["revision"])
            print("Trusted release manifest SHA-512:", digest)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        parser.exit(1, "Release signature or package verification failed. Do not install.\n")


if __name__ == "__main__":
    main()
