"""Prepare and install a digest-bound Debian/Ubuntu dependency set offline.

Use a clean connected build VM matching the intended guest's release, processor
and baseline packages. Never invoke apt update or download on the install VM.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import shutil
import tarfile
import tempfile

from deploy.native.media import DIGEST, digest, regular, root_directory, unique_pairs
from deploy.native.wazuh_install import host_target, require_vm, read_media, VERSION

CATALOG = "os-dependencies.json"
PACKAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+_%~-]{0,240}\.deb")
REQUIRED = ("adduser", "ca-certificates", "curl", "gnupg", "openssl", "tar",
            "gawk", "grep", "sed", "systemd", "procps", "libcap2-bin",
            "hostname", "iproute2", "debconf", "util-linux", "diffutils",
            "findutils", "coreutils", "passwd", "apt-transport-https", "nftables", "python3")


def platform_id():
    release = __import__("platform").freedesktop_os_release()
    if release.get("ID") not in {"ubuntu", "debian"}:
        raise ValueError("Unsupported dependency OS")
    return {"id": release["ID"], "version": release["VERSION_ID"], "target": host_target()}


def package_info(path):
    output = subprocess.check_output(["/usr/bin/dpkg-deb", "-f", str(path), "Package", "Version", "Architecture"],
                                     text=True, timeout=30)
    fields = dict(line.split(": ", 1) for line in output.splitlines())
    if set(fields) != {"Package", "Version", "Architecture"}:
        raise ValueError("Invalid Debian package metadata")
    return fields


def extract_vendor_packages(media, pin, destination):
    """Extract only exact architecture-matching central .debs from pinned media."""
    checksums = read_media(media, pin, host_target())
    staged = destination / "vendor-archive.tar.gz"
    with (media / "wazuh-offline.tar.gz").open("rb") as incoming, staged.open("xb") as outgoing:
        shutil.copyfileobj(incoming, outgoing, 1024 * 1024)
    if digest(staged) != checksums["wazuh-offline.tar.gz"]:
        raise ValueError("Vendor archive changed during staging")
    target = host_target().split("/")[1]
    required = {"wazuh-manager", "wazuh-indexer", "wazuh-dashboard", "filebeat"}
    packages = {}
    with tarfile.open(staged, "r:gz") as archive:
        for member in archive:
            name = Path(member.name).name
            if (not member.isfile() or not PACKAGE.fullmatch(name)
                    or not any(name.startswith(x + "_") or name.startswith(x + "-") for x in required)
                    or not name.endswith(("_" + target + ".deb", "-" + target + ".deb", "_all.deb"))):
                continue
            if not 0 < member.size < 2 * 1024 ** 3:
                raise ValueError("Unexpected vendor package size")
            path = destination / name
            with archive.extractfile(member) as incoming, path.open("xb") as outgoing:
                shutil.copyfileobj(incoming, outgoing, 1024 * 1024)
            info = package_info(path)
            package = info["Package"]
            if (package not in required or package in packages
                    or info["Architecture"] not in {target, "all"}
                    or (package != "filebeat" and info["Version"] != VERSION + "-1")):
                raise ValueError("Unexpected vendor package identity")
            packages[package] = path
    if set(packages) != required:
        raise ValueError("Vendor archive does not contain the exact central package set")
    return packages


def collect(directory, vendor_media=None, vendor_pin=None):
    """Resolve dependencies with signed apt indexes on a connected build VM.

    An empty dpkg status makes installed builder packages unavailable to the
    solver, so the download is not silently limited to its current baseline.
    No package installation or apt-source modification is performed.
    """
    if os.geteuid() != 0 or not directory.is_absolute() or directory.parent.resolve() != directory.parent:
        raise ValueError("Use a dedicated connected build VM administrator")
    if bool(vendor_media) != bool(vendor_pin):
        raise ValueError("Both verified vendor media and catalog digest required")
    directory.mkdir(mode=0o700, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="aegis-dependency-") as temp:
        workspace = Path(temp)
        status = workspace / "status"
        status.touch(mode=0o600)
        archives = workspace / "archives"
        archives.mkdir()
        (archives / "partial").mkdir()
        vendor = workspace / "vendor"
        vendor.mkdir()
        local = extract_vendor_packages(vendor_media, vendor_pin, vendor) if vendor_media else {}
        # apt's normal signature verification remains enabled; use an empty
        # package status file and private archive cache, never host packages.
        subprocess.run(["/usr/bin/apt-get", "--download-only", "--yes", "--no-remove",
                        "--no-install-recommends", "-o", "Dir::State::status=" + str(status),
                        "-o", "Dir::Cache::archives=" + str(archives),
                        "-o", "Acquire::AllowInsecureRepositories=false",
                        "-o", "APT::Get::AllowUnauthenticated=false", "install",
                        *REQUIRED, *map(str, local.values())],
                       check=True, timeout=3600)
        for path in sorted(archives.glob("*.deb")):
            regular(path)
            if local and package_info(path)["Package"] in local:
                continue
            with path.open("rb") as incoming, (directory / path.name).open("xb") as outgoing:
                shutil.copyfileobj(incoming, outgoing)
    return prepare(directory)


def prepare(directory):
    root_directory(directory)
    files = {}
    identity = platform_id()
    packages = set()
    for path in sorted(directory.iterdir()):
        if not PACKAGE.fullmatch(path.name):
            raise ValueError("Only Debian dependency packages are allowed")
        regular(path)
        info = package_info(path)
        if info["Architecture"] not in {"all", identity["target"].split("/")[1]} or info["Package"] in packages:
            raise ValueError("Wrong architecture or duplicate package")
        packages.add(info["Package"])
        files[path.name] = {"sha512": digest(path), "package": info}
    if not files:
        raise ValueError("Empty dependency media")
    raw = (json.dumps({"schema": 1, "platform": identity, "files": files},
                      sort_keys=True, separators=(",", ":")) + "\n").encode()
    with (directory / CATALOG).open("xb") as handle:
        handle.write(raw)
    return hashlib.sha512(raw).hexdigest()


def verify(directory, pin, identity=None):
    root_directory(directory)
    catalog = directory / CATALOG
    regular(catalog)
    with catalog.open("rb") as stream:
        raw = stream.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024 or not DIGEST.fullmatch(pin) or hashlib.sha512(raw).hexdigest() != pin:
        raise ValueError("Dependency catalog mismatch")
    data = json.loads(raw, object_pairs_hook=unique_pairs)
    if set(data) != {"schema", "platform", "files"} or data["schema"] != 1 or data["platform"] != (identity if identity is not None else platform_id()):
        raise ValueError("Dependency platform mismatch")
    files = data["files"]
    if not isinstance(files, dict) or not files or set(p.name for p in directory.iterdir()) != set(files) | {CATALOG}:
        raise ValueError("Incomplete or unexpected dependencies")
    for name, entry in files.items():
        if not PACKAGE.fullmatch(name) or set(entry) != {"sha512", "package"}:
            raise ValueError("Invalid dependency entry")
        path = directory / name
        regular(path)
        if digest(path) != entry["sha512"] or package_info(path) != entry["package"]:
            raise ValueError("Dependency package mismatch")
    return sorted(files)


def install(directory, pin, staging):
    require_vm()
    # Copy to a root-owned private directory and reverify to prevent changes
    # from removable media after the initial validation.
    names = verify(directory, pin)
    staging.mkdir(mode=0o700, exist_ok=False)
    import shutil
    for name in [*names, CATALOG]:
        with (directory / name).open("rb") as src, (staging / name).open("xb") as dst:
            shutil.copyfileobj(src, dst)
    names = verify(staging, pin)
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise ValueError("Offline network boundary changed")
    base = ["/usr/bin/apt-get", "--no-install-recommends",
            "--no-remove", "-o", "Acquire::Retries=0",
            "-o", "Dir::Etc::sourcelist=/dev/null", "-o", "Dir::Etc::sourceparts=-",
            "-o", "Dir::State::lists=/nonexistent"]
    packages = [str((staging / name).resolve()) for name in names]
    # Required baseline packages must already exist or be satisfiable by the
    # staged files. A missing package cannot be acquired from the WAN.
    subprocess.run([*base, "-s", "install", *packages, *REQUIRED], check=True, timeout=120)
    subprocess.run([*base, "-y", "install", *packages, *REQUIRED], check=True, timeout=1800)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("collect", "prepare", "verify", "install"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--sha512")
    parser.add_argument("--staging", type=Path)
    parser.add_argument("--approved-dedicated-vm", action="store_true")
    parser.add_argument("--approved-connected-builder", action="store_true")
    parser.add_argument("--vendor-media", type=Path)
    parser.add_argument("--vendor-sha512")
    args = parser.parse_args()
    try:
        if args.action == "collect":
            if not args.approved_connected_builder:
                raise ValueError("Explicit connected builder approval required")
            print(collect(args.directory, args.vendor_media, args.vendor_sha512))
        elif args.action == "prepare":
            print(prepare(args.directory))
        elif args.sha512 and args.action == "verify":
            verify(args.directory, args.sha512)
            print("Verified exact dependency media")
        elif args.sha512 and args.staging and args.approved_dedicated_vm:
            install(args.directory, args.sha512, args.staging)
        else:
            raise ValueError("Independent digest and explicit install approval required")
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, tarfile.TarError):
        parser.exit(1, "Offline dependency operation failed; no online fallback.\n")


if __name__ == "__main__":
    main()
