"""Cold native state backup and non-destructive restore/upgrade staging.

Only the native application workspace is captured, not a real Wazuh server.
Keep backups offline on owner-controlled encrypted storage.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat

from deploy.native.demo import private_directory, workspace
from deploy.native.media import unique_pairs, DIGEST

# Runtime-generated paths are regenerated on restore, not imported as config.
TRANSIENT = {"native.lock", "nginx.conf", "valkey.conf", "nginx.pid",
             "nginx-body", "nginx-proxy", "nginx-fastcgi", "nginx-uwsgi", "nginx-scgi"}
MAX_CATALOG = 64 * 1024 * 1024


def private_existing(path):
    if not path.is_absolute() or path.resolve() != path or not path.is_dir():
        raise ValueError("Existing canonical private directory required")
    private_directory(path)


def new_directory(path):
    if not path.is_absolute() or path.parent.resolve() != path.parent:
        raise ValueError("Canonical destination required")
    path.mkdir(mode=0o700, exist_ok=False)


@contextmanager
def stopped(state):
    private_existing(state)
    fd = os.open(state / "native.lock", os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CREAT | os.O_RDWR, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            raise ValueError("Invalid native lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if (state / "postgres/postmaster.pid").exists() or (state / "nginx.pid").exists():
            raise ValueError("Stop all native services before backing up")
        yield
    finally:
        os.close(fd)


def scan(root, exclude=False):
    entries = {}
    def visit(folder):
        for item in sorted(folder.iterdir()):
            relative = item.relative_to(root).as_posix()
            if exclude and item.parent == root and item.name in TRANSIENT:
                continue
            info = item.lstat()
            if info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise ValueError("Unsafe native state ownership or permissions")
            mode = stat.S_IMODE(info.st_mode) & 0o700
            if stat.S_ISDIR(info.st_mode):
                entries[relative] = {"directory": True, "mode": mode}
                visit(item)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                with item.open("rb") as stream:
                    checksum = hashlib.file_digest(stream, "sha512").hexdigest()
                entries[relative] = {"directory": False, "mode": mode, "size": info.st_size, "sha512": checksum}
            else:
                raise ValueError("Links and special files cannot be backed up")
    visit(root)
    return entries


def copy_entries(source, destination, entries):
    for name, info in entries.items():
        src, dst = source / name, destination / name
        if info["directory"]:
            dst.mkdir(mode=0o700)
        else:
            with src.open("rb") as incoming, dst.open("xb") as outgoing:
                shutil.copyfileobj(incoming, outgoing, 1024 * 1024)
                outgoing.flush()
                os.fsync(outgoing.fileno())
            dst.chmod(info["mode"])
    for name, info in reversed(list(entries.items())):
        if info["directory"]:
            (destination / name).chmod(info["mode"])


def backup(state, destination, mode):
    with stopped(state):
        if not (state / ("native-" + mode + ".json")).is_file():
            raise ValueError("Existing native workspace required")
        workspace(state, mode)
        if destination.is_relative_to(state):
            raise ValueError("Backup must be outside workspace")
        entries = scan(state, exclude=True)
        new_directory(destination)
        payload = destination / "state"
        payload.mkdir(mode=0o700)
        copy_entries(state, payload, entries)
        if scan(state, exclude=True) != entries or scan(payload) != entries:
            raise ValueError("Workspace changed during backup")
        raw = (json.dumps({"schema": 1, "mode": mode, "entries": entries}, sort_keys=True) + "\n").encode()
        if len(raw) > MAX_CATALOG:
            raise ValueError("Catalog too large")
        with (destination / "backup.json").open("xb") as file:
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())
        (destination / "backup.json").chmod(0o600)
        return hashlib.sha512(raw).hexdigest()


def restore(source, trusted, destination, mode, postgres_major=None):
    private_existing(source)
    if {p.name for p in source.iterdir()} != {"backup.json", "state"}:
        raise ValueError("Unexpected backup content")
    private_existing(source / "state")
    catalog = source / "backup.json"
    info = catalog.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Unsafe backup catalog")
    with catalog.open("rb") as file:
        raw = file.read(MAX_CATALOG + 1)
    if len(raw) > MAX_CATALOG or not DIGEST.fullmatch(trusted) or hashlib.sha512(raw).hexdigest() != trusted:
        raise ValueError("Backup catalog digest mismatch")
    manifest = json.loads(raw, object_pairs_hook=unique_pairs)
    if set(manifest) != {"schema", "mode", "entries"} or manifest["schema"] != 1 or manifest["mode"] != mode:
        raise ValueError("Backup mode/schema mismatch")
    # Enumerate actual filesystem first; never use untrusted catalog paths.
    payload = source / "state"
    entries = scan(payload)
    if entries != manifest["entries"] or not (payload / ("native-" + mode + ".json")).is_file():
        raise ValueError("Backup content mismatch")
    if any(name.split("/")[0] in TRANSIENT for name in entries):
        raise ValueError("Backup has transient state")
    if postgres_major is not None and (payload / "postgres/PG_VERSION").read_text().strip() != postgres_major:
        raise ValueError("PostgreSQL major upgrade requires a logical migration")
    if destination.is_relative_to(source):
        raise ValueError("Restore destination must be outside backup")
    new_directory(destination)
    copy_entries(payload, destination, entries)
    if scan(destination) != entries:
        raise ValueError("Restored candidate did not verify")
    workspace(destination, mode)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("backup", "restore", "stage-upgrade"):
        command = sub.add_parser(name)
        command.add_argument("source", type=Path)
        command.add_argument("destination", type=Path)
        command.add_argument("--mode", choices=("demo", "live"), required=True)
        if name != "backup":
            command.add_argument("--sha512", required=True)
        if name == "stage-upgrade":
            command.add_argument("--postgres-major", required=True)
    args = parser.parse_args()
    try:
        if args.action == "backup":
            print(backup(args.source, args.destination, args.mode))
        else:
            print(restore(args.source, args.sha512, args.destination, args.mode,
                          getattr(args, "postgres_major", None)))
    except (OSError, ValueError, TypeError, KeyError):
        parser.exit(1, "Native lifecycle operation failed; original state was not removed.\n")


if __name__ == "__main__":
    main()
