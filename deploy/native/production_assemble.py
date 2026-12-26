"""Assemble exact signed host payloads and verified runtime media locally.

Use a trusted release workstation, not a PR runner. The private Ed25519 key
never enters a release archive; physical acceptance must be signed separately.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import shutil
import subprocess
import tempfile
import zipfile

from deploy.native import release, release_manifest as manifest
from deploy.native.production_gate import HOST_BY_TARGET, bounded_json
from deploy.native.media import regular, digest, DIGEST


def sign_record(record, signature, private_key, public_key, fingerprint):
    regular(private_key)
    if os.name == "posix":
        info = private_key.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Owner-only release signing key required")
    if signature.exists() or signature.is_symlink():
        raise ValueError("Refusing to overwrite signature")
    fd = os.open(signature, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as output:
        subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", str(private_key),
                        "-in", str(record)], stdout=output, check=True, timeout=60)
    manifest.verify_signature(record, signature, public_key, fingerprint)


def vendor_bundle(source, output, architecture, entry):
    from deploy.native.wazuh_install import read_media
    from deploy.native.wazuh_dependencies import verify
    target = "linux/" + architecture
    if set(entry) != {"vendor", "dependencies"}:
        raise ValueError("Independent vendor and dependency catalog pins required")
    vendor, dependencies = source / "vendor", source / "dependencies"
    read_media(vendor, entry["vendor"], target)
    names = verify(dependencies, entry["dependencies"],
                   {"id": "ubuntu", "version": "24.04", "target": target})
    from deploy.native.wazuh_dependencies import CATALOG
    from deploy.native.wazuh_install import FILES
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as bundle:
        for name in sorted(FILES | {"wazuh-media.json"}):
            bundle.write(vendor / name, "vendor/" + name)
        for name in [*names, CATALOG]:
            bundle.write(dependencies / name, "dependencies/" + name)
        bundle.writestr("vendor.sha512", entry["vendor"] + "\n")
        bundle.writestr("dependencies.sha512", entry["dependencies"] + "\n")
    if output.stat().st_size >= 2 * 1024 ** 3:
        raise ValueError("Vendor archive exceeds release asset limit")


def assemble(source, output, revision, inputs, input_pin, private_key, public_key, fingerprint):
    if not re.fullmatch(r"[0-9a-f]{40}", revision) or not DIGEST.fullmatch(input_pin) or digest(inputs) != input_pin:
        raise ValueError("Independent verified input inventory required")
    data = bounded_json(inputs)
    if set(data) != set(manifest.TARGETS) | {"wazuh-linux-amd64", "wazuh-linux-arm64"}:
        raise ValueError("Six native platform inputs and both verified vendor closures required")
    if any(p.resolve().is_relative_to(output.resolve()) for p in (private_key, public_key, inputs)):
        raise ValueError("Trusted key and inventory must remain outside release output")
    output.mkdir(mode=0o700, exist_ok=False)
    for target in manifest.TARGETS:
        target_slash = target.replace("-", "/", 1)
        host = source / target / "host"
        media = source / target / "media"
        entry = data[target]
        names = release.host_files(host, target_slash)
        required = {"runtime_catalog", "host"} | ({"dmg"} if target.startswith("macos-") else set())
        if set(entry) != required or entry["host"] != {n: digest(host / n) for n in names}:
            raise ValueError("Signed host payload differs from trusted input inventory")
        setup = output / ("setup-" + HOST_BY_TARGET[target] + ".zip")
        with zipfile.ZipFile(setup, "x", compression=zipfile.ZIP_DEFLATED) as bundle:
            for name in names:
                bundle.write(host / name, name)
        with (output / (setup.name + ".sha512")).open("x") as handle:
            handle.write(digest(setup) + "\n")
        with tempfile.TemporaryDirectory(prefix="aegis-release-") as temp:
            pin = release.package(media, entry["runtime_catalog"], target_slash, revision,
                                  output / (target + ".zip"), Path(temp) / "verified", host, True)
        with (output / (target + ".zip.sha512")).open("x") as handle:
            handle.write(pin + "\n")
        if target.startswith("macos-"):
            image = source / target / "installer.dmg"
            regular(image)
            if not DIGEST.fullmatch(entry["dmg"]) or digest(image) != entry["dmg"]:
                raise ValueError("Disk image differs from independently verified input inventory")
            destination = output / (target + ".dmg")
            with image.open("rb") as incoming, destination.open("xb") as outgoing:
                shutil.copyfileobj(incoming, outgoing)
            if digest(destination) != entry["dmg"]:
                raise ValueError("Disk image changed during assembly")
            with (output / (destination.name + ".sha512")).open("x") as handle:
                handle.write(entry["dmg"] + "\n")
    for arch in ("amd64", "arm64"):
        name = "wazuh-linux-" + arch
        destination = output / (name + ".zip")
        vendor_bundle(source / name, destination, arch, data[name])
        with (output / (name + ".zip.sha512")).open("x") as handle:
            handle.write(digest(destination) + "\n")
    pin = manifest.catalog(output, revision, "production")
    sign_record(output / manifest.CATALOG, output / manifest.SIGNATURE, private_key, public_key, fingerprint)
    if manifest.verify(output, revision, public_key, fingerprint, "production") != pin:
        raise ValueError("Production candidate did not verify")
    print(pin)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--revision", required=True)
    p.add_argument("--inputs", type=Path, required=True)
    p.add_argument("--inputs-sha512", required=True)
    p.add_argument("--private-key", type=Path, required=True)
    p.add_argument("--public-key", type=Path, required=True)
    p.add_argument("--fingerprint", required=True)
    p.add_argument("--approved-release-workstation", action="store_true", required=True)
    args = p.parse_args()
    try:
        assemble(args.source, args.output, args.revision, args.inputs, args.inputs_sha512,
                 args.private_key, args.public_key, args.fingerprint)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, zipfile.BadZipFile):
        p.exit(1, "Production assembly failed. No publication or replacement of existing assets.\n")


if __name__ == "__main__":
    main()
