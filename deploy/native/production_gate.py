"""Verify signed native production artifacts and explicit physical acceptance.

Nothing is published by this module. The protected release workflow performs
independent publisher-signature checks before the final publication step.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import zipfile

from deploy.native import release_manifest as manifest
from deploy.native.media import digest, regular, unique_pairs

TARGET_GATES = {"offline_install", "native_live", "reboot_recovery", "publisher_verified", "no_docker"}
WAZUH_GATES = {"real_install", "lan_enrollment", "telemetry", "backup_restore", "candidate_upgrade"}
HOST_BY_TARGET = {"linux-amd64": "ubuntu-latest", "linux-arm64": "ubuntu-24.04-arm",
                  "windows-amd64": "windows-latest", "windows-arm64": "windows-11-arm",
                  "macos-amd64": "macos-15-intel", "macos-arm64": "macos-latest"}


def executable_names(target):
    names = ["aegisbridge-native-setup.exe"] if target.startswith("windows-") else ["aegisbridge-native-setup"]
    if target.startswith("macos-"):
        names.append("native-macos-vm")
    return names


def bounded_json(path):
    regular(path)
    with path.open("rb") as stream:
        data = stream.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise ValueError("Oversized signed record")
    return json.loads(data, object_pairs_hook=unique_pairs)


def acceptance(record, revision, pin):
    if set(record) != {"schema", "revision", "catalog_sha512", "targets", "wazuh"}:
        raise ValueError("Invalid physical acceptance record")
    if record["schema"] != 1 or record["revision"] != revision or record["catalog_sha512"] != pin:
        raise ValueError("Physical acceptance is not bound to this exact release")
    if set(record["targets"]) != set(manifest.TARGETS):
        raise ValueError("Physical acceptance missing a platform")
    for target in manifest.TARGETS:
        gates = record["targets"][target]
        if set(gates) != TARGET_GATES or any(value is not True for value in gates.values()):
            raise ValueError("Physical acceptance is incomplete")
    if set(record["wazuh"]) != WAZUH_GATES or any(value is not True for value in record["wazuh"].values()):
        raise ValueError("Native Wazuh acceptance is incomplete")


def verify(directory, record, signature, key, fingerprint, revision):
    pin = manifest.verify(directory, revision, key, fingerprint, "production")
    manifest.verify_signature(record, signature, key, fingerprint)
    acceptance(bounded_json(record), revision, pin)
    for target in manifest.TARGETS:
        with zipfile.ZipFile(directory / (target + ".zip")) as archive:
            notice = archive.getinfo("NOTICE.txt")
            if notice.file_size > 1024 or not archive.read(notice).startswith(b"Production candidate."):
                raise ValueError("A development preview may not be promoted")
            names = executable_names(target)
            with zipfile.ZipFile(directory / ("setup-" + HOST_BY_TARGET[target] + ".zip")) as standalone:
                if sorted(standalone.namelist()) != sorted(names):
                    raise ValueError("Unexpected standalone package files")
                for name in names:
                    if archive.getinfo(name).file_size != standalone.getinfo(name).file_size or not 0 < archive.getinfo(name).file_size < 256 * 1024 ** 2:
                        raise ValueError("Standalone and integrated installer differ")
                    with archive.open(name) as a, standalone.open(name) as b:
                        if hashlib.file_digest(a, "sha512").digest() != hashlib.file_digest(b, "sha512").digest():
                            raise ValueError("Standalone and integrated installer differ")
    return pin


def extract_platform(directory, target, output, key, fingerprint, revision):
    """Verify owner-signed catalog and extract only exact host binaries."""
    if target not in manifest.TARGETS or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Invalid platform or revision")
    path = directory / manifest.CATALOG
    manifest.verify_signature(path, directory / manifest.SIGNATURE, key, fingerprint)
    data = bounded_json(path)
    if data.get("kind") != "production" or data.get("revision") != revision:
        raise ValueError("Not a signed production catalog")
    archive_path = directory / (target + ".zip")
    regular(archive_path)
    if data["files"][archive_path.name] != {"sha512": digest(archive_path), "size": archive_path.stat().st_size}:
        raise ValueError("Platform archive changed")
    names = executable_names(target)
    output.mkdir(mode=0o700, exist_ok=False)
    with zipfile.ZipFile(archive_path) as archive:
        members = archive.namelist()
        if len(members) != len(set(members)):
            raise ValueError("Duplicate platform archive entry")
        notice = archive.getinfo("NOTICE.txt")
        if notice.file_size > 1024 or not archive.read(notice).startswith(b"Production candidate."):
            raise ValueError("Development artifact may not be promoted")
        for name in names:
            info = archive.getinfo(name)
            if not 0 < info.file_size < 256 * 1024 ** 2:
                raise ValueError("Invalid host executable size")
            with archive.open(info) as source, (output / name).open("xb") as destination:
                import shutil
                shutil.copyfileobj(source, destination)
            (output / name).chmod(0o700)


def verify_macos_image(directory, target, key, fingerprint, revision, team):
    from deploy.native.macos_dmg import verify as verify_image
    if target not in {"macos-amd64", "macos-arm64"} or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Invalid macOS target or revision")
    path = directory / manifest.CATALOG
    manifest.verify_signature(path, directory / manifest.SIGNATURE, key, fingerprint)
    data = bounded_json(path)
    if data.get("kind") != "production" or data.get("revision") != revision:
        raise ValueError("Not a signed production catalog")
    for suffix in (".zip", ".dmg"):
        asset = directory / (target + suffix)
        regular(asset)
        if data["files"][asset.name] != {"sha512": digest(asset), "size": asset.stat().st_size}:
            raise ValueError("Signed platform asset changed")
    verify_image(directory / (target + ".dmg"), directory / (target + ".zip"), team)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("verify", "extract-platform", "verify-macos-image"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--public-key", type=Path, required=True)
    parser.add_argument("--fingerprint", required=True)
    parser.add_argument("--acceptance", type=Path)
    parser.add_argument("--signature", type=Path)
    parser.add_argument("--target")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--team")
    args = parser.parse_args()
    try:
        if args.action == "verify" and args.acceptance and args.signature:
            print(verify(args.directory, args.acceptance, args.signature,
                         args.public_key, args.fingerprint, args.revision))
        elif args.action == "extract-platform" and args.target and args.output:
            extract_platform(args.directory, args.target, args.output, args.public_key,
                             args.fingerprint, args.revision)
        elif args.action == "verify-macos-image" and args.target and args.team:
            verify_macos_image(args.directory, args.target, args.public_key, args.fingerprint, args.revision, args.team)
        else:
            raise ValueError("Missing gate inputs")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, zipfile.BadZipFile):
        parser.exit(1, "Production release gate failed. No publication.\n")


if __name__ == "__main__":
    main()
