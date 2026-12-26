"""Cold Wazuh recovery in an explicitly approved, disconnected systemd VM.

Backups contain credentials and telemetry: keep them on private encrypted media.
Restore is same-package-version only, with retained original directories.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import stat
import subprocess
import tarfile

from deploy.native.media import DIGEST, digest, regular, unique_pairs
from deploy.native.wazuh_install import require_vm, SERVICES, host_target

ROOTS = ("var/ossec", "etc/wazuh-indexer", "var/lib/wazuh-indexer",
         "etc/wazuh-dashboard", "etc/filebeat", "var/lib/filebeat")
OPTIONAL = ("var/lib/wazuh-dashboard",)
PACKAGES = ("wazuh-manager", "wazuh-indexer", "filebeat", "wazuh-dashboard")
ARCHIVE = "wazuh-state.tar"
CATALOG = "wazuh-state.json"


def versions():
    output = subprocess.check_output(["/usr/bin/dpkg-query", "-W", "-f=${Package}=${Version}\\n", *PACKAGES],
                                     text=True, timeout=30)
    result = dict(line.split("=", 1) for line in output.splitlines())
    if set(result) != set(PACKAGES) or any(not x for x in result.values()):
        raise ValueError("Incomplete Wazuh package installation")
    return result


def systemctl(action, service, check=True):
    return subprocess.run(["/usr/bin/systemctl", action, service], check=check, timeout=180,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode


def stop():
    for service in reversed(SERVICES):
        systemctl("stop", service)
    for service in SERVICES:
        if systemctl("is-active", service, check=False) == 0:
            raise ValueError("Wazuh service remained active")


def start():
    for service in SERVICES:
        systemctl("start", service)
    for service in SERVICES:
        systemctl("is-active", service)


def member_root(name, roots):
    p = PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts or "." in p.parts or p.as_posix() != name.rstrip("/"):
        raise ValueError("Unsafe archive path")
    for root in roots:
        if name == root or name.startswith(root + "/"):
            return root
    raise ValueError("Unexpected Wazuh archive path")


def validate_archive(path, roots):
    # Reject path traversal, special files, duplicate paths, hard links and
    # links escaping their approved component. No extraction before validation.
    seen = set()
    symlinks = set()
    with tarfile.open(path, "r:") as stream:
        for member in stream:
            name = member.name.rstrip("/")
            root = member_root(name, roots)
            if name in seen or len(seen) >= 2_000_000:
                raise ValueError("Duplicate or excessive archive members")
            seen.add(name)
            if member.issym():
                resolved = posixpath.normpath(posixpath.join(posixpath.dirname(name), member.linkname))
                if member.linkname.startswith("/") or member_root(resolved, roots) != root:
                    raise ValueError("Unsafe Wazuh symlink")
                symlinks.add(name)
            elif not (member.isfile() or member.isdir()):
                raise ValueError("Unsupported archive member")
            if name == root and not member.isdir():
                raise ValueError("Wazuh component must be a directory")
        if not set(roots).issubset(seen):
            raise ValueError("Missing Wazuh component")
    for name in seen:
        if any(parent.as_posix() in symlinks for parent in PurePosixPath(name).parents):
            raise ValueError("Archive member below a symbolic link")


def safe_directory(path):
    if path.resolve() != path.absolute():
        raise ValueError("Canonical private directory required")
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Private backup directory required")


def backup(destination):
    require_vm()
    package_versions = versions()
    roots = ROOTS + tuple(p for p in OPTIONAL if Path("/" + p).is_dir())
    for root in roots:
        path = Path("/" + root)
        if not path.is_dir() or path.resolve() != path:
            raise ValueError("Missing or linked Wazuh component")
        if destination.absolute().is_relative_to(path):
            raise ValueError("Backup cannot be in a captured component")
    destination.mkdir(mode=0o700, exist_ok=False)
    safe_directory(destination)
    active = [systemctl("is-active", s, check=False) == 0 for s in SERVICES]
    if any(active) and not all(active):
        raise ValueError("Resolve partial service health before taking a backup")
    try:
        stop()
        archive = destination / ARCHIVE
        subprocess.run(["/usr/bin/tar", "--create", "--numeric-owner", "--acls", "--xattrs",
                        "--hard-dereference", "--file", str(archive), "--directory", "/", *roots],
                       check=True, timeout=3600, umask=0o077)
        validate_archive(archive, roots)
        raw = (json.dumps({"schema": 1, "target": host_target(), "packages": package_versions,
                           "roots": roots, "sha512": digest(archive)},
                          sort_keys=True, separators=(",", ":")) + "\n").encode()
        with (destination / CATALOG).open("xb") as stream:
            stream.write(raw)
        (destination / CATALOG).chmod(0o600)
        return hashlib.sha512(raw).hexdigest()
    finally:
        if all(active):
            start()


def verify(source, pin):
    safe_directory(source)
    catalog = source / CATALOG
    regular(catalog)
    with catalog.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536 or not DIGEST.fullmatch(pin) or hashlib.sha512(raw).hexdigest() != pin:
        raise ValueError("Wazuh backup catalog mismatch")
    data = json.loads(raw, object_pairs_hook=unique_pairs)
    if (set(data) != {"schema", "target", "packages", "roots", "sha512"}
            or data["schema"] != 1 or data["target"] != host_target() or data["packages"] != versions()
            or data["roots"] not in [list(ROOTS), list(ROOTS + OPTIONAL)]):
        raise ValueError("Wazuh backup requires identical installed package versions and architecture")
    archive = source / ARCHIVE
    regular(archive)
    if digest(archive) != data["sha512"]:
        raise ValueError("Wazuh archive digest mismatch")
    validate_archive(archive, data["roots"])
    return data


def restore(source, pin, candidate):
    require_vm()
    data = verify(source, pin)
    candidate.mkdir(mode=0o700, exist_ok=False)
    safe_directory(candidate)
    original = candidate / "original"
    staged = candidate / "restored"
    original.mkdir(mode=0o700)
    staged.mkdir(mode=0o700)
    # Preserve all prior data. Require one filesystem to make each component
    # rename atomic. No copying over active data or deleting the old workspace.
    for root in data["roots"]:
        target = Path("/" + root)
        if (target.resolve() != target or not target.is_dir() or candidate.absolute().is_relative_to(target)
                or target.stat().st_dev != staged.stat().st_dev):
            raise ValueError("Restore requires canonical components on the same filesystem")
        (original / root).parent.mkdir(parents=True, exist_ok=True)
    # Source is a private root-owned folder; check its digest again after copy
    # to eliminate removable-media modification between verification/extraction.
    import shutil
    copied = candidate / ARCHIVE
    with (source / ARCHIVE).open("rb") as incoming, copied.open("xb") as outgoing:
        shutil.copyfileobj(incoming, outgoing)
    copied.chmod(0o600)
    if digest(copied) != data["sha512"]:
        raise ValueError("Staged backup digest mismatch")
    validate_archive(copied, data["roots"])
    subprocess.run(["/usr/bin/tar", "--extract", "--numeric-owner", "--same-owner", "--same-permissions",
                    "--acls", "--xattrs", "--file", str(copied), "--directory", str(staged)],
                   check=True, timeout=3600)
    moved = []
    journal = candidate / "restore-journal.jsonl"
    def record(root, action):
        with journal.open("a") as handle:
            handle.write(json.dumps({"component": root, "action": action}) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        journal.chmod(0o600)
    try:
        stop()
        for root in data["roots"]:
            target = Path("/" + root)
            record(root, "retain-original")
            os.rename(target, original / root)
            moved.append(root)
            record(root, "install-restored")
            os.rename(staged / root, target)
        start()
        record("", "services-active")
    except (OSError, ValueError, subprocess.SubprocessError):
        stop()
        for root in reversed(moved):
            target = Path("/" + root)
            if target.exists():
                os.rename(target, staged / root)
            os.rename(original / root, target)
            record(root, "rolled-back")
        start()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("backup", "verify", "restore"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--sha512")
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--approved-dedicated-vm", action="store_true")
    args = parser.parse_args()
    try:
        if args.action == "verify" and args.sha512:
            verify(args.directory, args.sha512)
            print("Verified same-version Wazuh backup")
        elif args.action == "backup" and args.approved_dedicated_vm:
            print(backup(args.directory))
        elif args.action == "restore" and args.approved_dedicated_vm and args.sha512 and args.candidate:
            restore(args.directory, args.sha512, args.candidate)
            print("Wazuh services active; prior workspace retained. Verify endpoint telemetry.")
        else:
            raise ValueError("Explicit approval and independent digest required")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, tarfile.TarError):
        parser.exit(1, "Wazuh recovery failed; retain all backup and candidate directories.\n")


if __name__ == "__main__":
    main()
