"""Verify immutable VM media and stage a private mutable disk, without booting."""
import argparse
import os
from pathlib import Path
import platform
import shutil
import tarfile

from deploy.native.media import stage

NAMES = {"kernel", "initrd", "disk.raw"}
LIMITS = {"kernel": 128 * 1024**2, "initrd": 512 * 1024**2, "disk.raw": 24 * 1024**3}


def unpack(archive, output):
    output.mkdir(mode=0o700, exist_ok=False)
    with tarfile.open(archive, "r:") as tar:
        members = tar.getmembers()
        if len(members) != 3 or {m.name for m in members} != NAMES or any(
            not m.isfile() or not 0 < m.size <= LIMITS[m.name] for m in members
        ):
            raise ValueError("Unexpected VM archive contents")
        for member in members:
            path = output / member.name
            with tar.extractfile(member) as incoming, path.open("xb") as dest:
                shutil.copyfileobj(incoming, dest, 1024 * 1024)
            path.chmod(0o600)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", type=Path)
    parser.add_argument("staging", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--sha512", required=True)
    args = parser.parse_args()
    try:
        if platform.system() != "Darwin":
            raise ValueError("macOS required")
        arch = {"arm64": "arm64", "x86_64": "amd64"}[platform.machine()]
        archive = stage(args.media, args.sha512, "macos/" + arch, args.staging)
        print(unpack(archive, args.output))
    except (OSError, ValueError, TypeError, KeyError, tarfile.TarError):
        parser.exit(1, "VM staging failed; no existing disk was replaced.\n")


if __name__ == "__main__":
    main()
