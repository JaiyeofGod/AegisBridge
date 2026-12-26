"""Install independently verified Wazuh 4.14.12 media in a dedicated offline VM.

No download, automatic LAN binding, credential export, or host installation.
The vendor assistant is privileged: review its exact digest before authorization.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import stat
import subprocess

from deploy.native.media import DIGEST, unique_pairs

VERSION = "4.14.12"
FILES = {"wazuh-install.sh", "wazuh-offline.tar.gz"}
SERVICES = ("wazuh-indexer", "wazuh-manager", "filebeat", "wazuh-dashboard")


def read_media(source, pin, target):
    catalog = source / "wazuh-media.json"
    if source.is_symlink() or not source.is_dir() or catalog.is_symlink():
        raise ValueError("Invalid media directory")
    with catalog.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536 or not DIGEST.fullmatch(pin) or hashlib.sha512(raw).hexdigest() != pin:
        raise ValueError("Wazuh catalog digest mismatch")
    data = json.loads(raw, object_pairs_hook=unique_pairs)
    if set(data) != {"schema", "version", "target", "files"} or data["schema"] != 1 or data["version"] != VERSION or data["target"] != target or set(data["files"]) != FILES:
        raise ValueError("Unsupported vendor media")
    if {p.name for p in source.iterdir()} != FILES | {"wazuh-media.json"}:
        raise ValueError("Unexpected media contents (never bundle private keys)")
    for name in FILES:
        p = source / name
        info = p.lstat()
        entry = data["files"][name]
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not isinstance(entry, str) or not DIGEST.fullmatch(entry):
            raise ValueError("Invalid Wazuh media entry")
        with p.open("rb") as stream:
            if hashlib.file_digest(stream, "sha512").hexdigest() != entry:
                raise ValueError("Wazuh media file digest mismatch")
    return data["files"]


def prepare(source, script_pin, archive_pin):
    """Catalog exactly two independently verified vendor files."""
    from deploy.native.media import digest, regular
    if source.is_symlink() or not source.is_dir() or {p.name for p in source.iterdir()} != FILES:
        raise ValueError("Unexpected vendor media")
    files = {"wazuh-install.sh": script_pin, "wazuh-offline.tar.gz": archive_pin}
    for name, pin in files.items():
        regular(source / name)
        if not DIGEST.fullmatch(pin) or digest(source / name) != pin:
            raise ValueError("Independent vendor digest mismatch")
    raw = (json.dumps({"schema": 1, "version": VERSION, "target": host_target(),
                       "files": files}, sort_keys=True, separators=(",", ":")) + "\n").encode()
    with (source / "wazuh-media.json").open("xb") as handle:
        handle.write(raw)
    return hashlib.sha512(raw).hexdigest()


def host_target():
    return {"x86_64": "linux/amd64", "aarch64": "linux/arm64"}[platform.machine()]


def require_vm():
    if platform.system() != "Linux" or os.geteuid() != 0:
        raise ValueError("Install requires a dedicated Linux VM administrator")
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise ValueError("Disconnect all non-loopback guest networking first")
    if not Path("/run/systemd/system").is_dir() or subprocess.run(
        ["/usr/bin/systemd-detect-virt", "--vm", "--quiet"], check=False).returncode:
        raise ValueError("Refusing an unverified dedicated systemd VM")


def install(source, pin, work, dependencies=None, dependency_pin=None):
    require_vm()
    for path in ("/var/ossec", "/etc/wazuh-indexer", "/etc/wazuh-dashboard", "/etc/filebeat",
                 "/var/lib/wazuh-indexer"):
        if Path(path).exists():
            raise ValueError("Existing Wazuh/Filebeat data detected; no changes made")
    hashes = read_media(source, pin, host_target())
    work.mkdir(mode=0o700, exist_ok=False)
    for name in FILES:
        dest = work / name
        with (source / name).open("rb") as incoming, dest.open("xb") as outgoing:
            shutil.copyfileobj(incoming, outgoing, 1024 * 1024)
        dest.chmod(0o600)
        with dest.open("rb") as stream:
            if hashlib.file_digest(stream, "sha512").hexdigest() != hashes[name]:
                raise ValueError("Staged file digest mismatch")
    if bool(dependencies) != bool(dependency_pin):
        raise ValueError("Both offline dependency media and its independent digest required")
    if dependencies is not None:
        from deploy.native.wazuh_dependencies import install as install_dependencies
        install_dependencies(dependencies, dependency_pin, work / "os-dependencies")
    # Vendor output can contain administrator passwords. Never print or upload it.
    env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": str(work), "LANG": "C.UTF-8"}
    fd = os.open(work / "install.private.log", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as output:
        subprocess.run(["/bin/bash", "wazuh-install.sh", "--offline-installation", "-a"],
                       cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=output,
                       stderr=subprocess.STDOUT, check=True, timeout=3600, umask=0o077)
    from deploy.native.wazuh_recovery import versions, stop, start
    from deploy.local.wazuh import hardened_enrollment_ciphers
    try:
        installed = versions()
        if any(installed[name] != VERSION + "-1" for name in SERVICES if name != "filebeat"):
            raise ValueError("Installed Wazuh package version does not match the approved release")
        config = Path("/var/ossec/etc/ossec.conf")
        original = config.read_text()
        hardened = hardened_enrollment_ciphers(original)
        if hardened != original:
            stop()
            config.write_text(hardened)
            start()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        stop()
        raise
    for service in SERVICES:
        subprocess.run(["/usr/bin/systemctl", "is-active", "--quiet", service], check=True)
    print("Vendor services active. Review private install output, TLS and read-only identity before connecting AegisBridge.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", type=Path)
    parser.add_argument("--sha512")
    parser.add_argument("--prepare-script-sha512")
    parser.add_argument("--prepare-archive-sha512")
    parser.add_argument("--install-directory", type=Path)
    parser.add_argument("--approved-dedicated-vm", action="store_true")
    parser.add_argument("--dependencies", type=Path)
    parser.add_argument("--dependency-sha512")
    args = parser.parse_args()
    try:
        if args.prepare_script_sha512 or args.prepare_archive_sha512:
            if not args.prepare_script_sha512 or not args.prepare_archive_sha512 or args.install_directory or args.sha512:
                raise ValueError("Both vendor digests required for preparation")
            print(prepare(args.media, args.prepare_script_sha512, args.prepare_archive_sha512))
            return
        if not args.sha512:
            raise ValueError("Catalog digest required")
        if args.install_directory:
            if not args.approved_dedicated_vm:
                raise ValueError("Explicit approval required")
            install(args.media, args.sha512, args.install_directory, args.dependencies, args.dependency_sha512)
        else:
            read_media(args.media, args.sha512, host_target())
            print("Verified Wazuh vendor media; installation not attempted.")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        parser.exit(1, "Wazuh media or installation failed; inspect private logs. No cleanup performed.\n")


if __name__ == "__main__":
    main()
