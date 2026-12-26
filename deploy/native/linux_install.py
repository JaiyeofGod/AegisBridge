"""Import verified development rootfs in a disposable, isolated Linux VM."""
import argparse
import os
from pathlib import Path
import platform
import socket
import subprocess

from deploy.native.media import stage


def install(media, checksum, staging, destination):
    if platform.system() != "Linux" or os.geteuid() != 0:
        raise ValueError("Dedicated Linux VM administrator required")
    if set(name for _, name in socket.if_nameindex()) != {"lo"}:
        raise ValueError("Guest must have only loopback networking")
    if subprocess.run(["/usr/bin/systemd-detect-virt", "--vm", "--quiet"]).returncode:
        raise ValueError("Refusing to extract privileged rootfs on a host")
    if not destination.is_absolute() or destination.parent.resolve() != destination.parent:
        raise ValueError("Canonical fresh install directory required")
    arch = {"x86_64": "amd64", "aarch64": "arm64"}[platform.machine()]
    rootfs = stage(media, checksum, "linux/" + arch, staging)
    if rootfs.suffix != ".tar":
        raise ValueError("Expected reviewed runtime tar")
    destination.mkdir(mode=0o700, exist_ok=False)
    # Trust boundary: digest supplied independently by administrator, rootfs is
    # privileged OS media; never use an unsigned/unreviewed catalog.
    subprocess.run(["/usr/bin/tar", "--extract", "--numeric-owner",
                    "--file", str(rootfs), "--directory", str(destination)],
                   check=True, timeout=900, env={"PATH": "/usr/bin:/bin"})
    # Docker export excludes its generated hosts file. Install the fixed
    # aliases into the trusted imported guest, never into the actual host.
    hosts = destination / "etc/hosts"
    if hosts.is_symlink():
        raise ValueError("Unexpected guest hosts link")
    with hosts.open("a", encoding="utf-8") as stream:
        stream.write("\n127.0.0.1 postgres valkey seaweedfs wazuh.indexer\n")
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", type=Path)
    parser.add_argument("staging", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--sha512", required=True)
    parser.add_argument("--approved-dedicated-vm", required=True, action="store_true")
    args = parser.parse_args()
    try:
        print(install(args.media, args.sha512, args.staging, args.destination))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        parser.exit(1, "Linux import failed. Existing installations were not removed.\n")


if __name__ == "__main__":
    main()
