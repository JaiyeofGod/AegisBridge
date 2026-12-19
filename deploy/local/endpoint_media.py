"""Assemble offline endpoint media from independently trusted native artifacts.

This is a preparer-side utility; there are no downloads, enrollments, keys or
Docker calls. Verify the helper digest on the endpoint before executing it.
"""
import argparse
import hashlib
import json
import re
import shutil
from pathlib import Path

from deploy.local.agent import MAX_PACKAGE, package_names

MANIFEST = "endpoint.json"
TARGETS = {
    "windows/amd64": ("Windows", "amd64", "windows-agent.ps1"),
    "macos/amd64": ("Darwin", "amd64", "AegisBridgeAgent"),
    "macos/arm64": ("Darwin", "arm64", "AegisBridgeAgent"),
    "linux/amd64": ("Linux", "amd64", "AegisBridgeAgent"),
    "linux/arm64": ("Linux", "arm64", "AegisBridgeAgent"),
}
DIGEST = re.compile(r"[0-9a-f]{128}")
MAX_HELPER = 128 * 1024 * 1024


def digest_file(path, limit):
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)() or not path.is_file():
        raise ValueError("Expected an unlinked regular media file.")
    digest = hashlib.sha512()
    count = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            count += len(block)
            if count > limit:
                raise ValueError("Media file exceeds size limit.")
            digest.update(block)
    if not count:
        raise ValueError("Media file is empty.")
    return digest.hexdigest()


def trusted(value):
    if not isinstance(value, str) or not DIGEST.fullmatch(value.lower()):
        raise ValueError("Supply an independently trusted SHA-512.")
    return value.lower()


def verify(directory, expected, target=None):
    directory = Path(directory)
    if directory.is_symlink() or getattr(directory, "is_junction", lambda: False)() or not directory.is_dir():
        raise ValueError("Expected an unlinked media directory.")
    manifest = directory / MANIFEST
    if digest_file(manifest, 8192) != trusted(expected):
        raise ValueError("Endpoint media catalog digest mismatch.")
    with manifest.open("rb") as stream:
        raw = stream.read(8193)
    if len(raw) > 8192 or hashlib.sha512(raw).hexdigest() != trusted(expected):
        raise ValueError("Endpoint media catalog changed.")
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) != {"format", "target", "helper", "package", "helper_sha512", "package_sha512"} or type(data["format"]) is not int or data["format"] != 1:
        raise ValueError("Invalid endpoint media catalog.")
    if not isinstance(data["target"], str) or data["target"] not in TARGETS or (target and target != data["target"]):
        raise ValueError("Endpoint media target mismatch.")
    system, machine, helper = TARGETS[data["target"]]
    if data["helper"] != helper or data["package"] not in package_names(system, machine):
        raise ValueError("Unrecognized native media filename.")
    if {item.name for item in directory.iterdir()} != {MANIFEST, helper, data["package"]}:
        raise ValueError("Unexpected endpoint media contents; keys must be transferred separately.")
    if digest_file(directory / helper, MAX_HELPER) != trusted(data["helper_sha512"]):
        raise ValueError("Endpoint helper SHA-512 mismatch.")
    if digest_file(directory / data["package"], MAX_PACKAGE) != trusted(data["package_sha512"]):
        raise ValueError("Endpoint package SHA-512 mismatch.")
    return data


def assemble(destination, target, helper, package, helper_digest, package_digest):
    if target not in TARGETS:
        raise ValueError("Unsupported endpoint target.")
    destination, helper, package = map(Path, (destination, helper, package))
    system, machine, helper_name = TARGETS[target]
    if helper.name != helper_name or package.name not in package_names(system, machine):
        raise ValueError("Select native files for the target.")
    helper_digest, package_digest = trusted(helper_digest), trusted(package_digest)
    if digest_file(helper, MAX_HELPER) != helper_digest or digest_file(package, MAX_PACKAGE) != package_digest:
        raise ValueError("Source media digest mismatch.")
    destination.mkdir(mode=0o700)  # existing destinations are never overwritten
    try:
        for source, limit in ((helper, MAX_HELPER), (package, MAX_PACKAGE)):
            with source.open("rb") as incoming, (destination / source.name).open("xb") as output:
                count = 0
                for block in iter(lambda: incoming.read(1024 * 1024), b""):
                    count += len(block)
                    if count > limit:
                        raise ValueError("Media file exceeds size limit.")
                    output.write(block)
        if system != "Windows":
            (destination / helper_name).chmod(0o700)
        data = dict(format=1, target=target, helper=helper_name, package=package.name,
                    helper_sha512=helper_digest, package_sha512=package_digest)
        raw = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode()
        (destination / MANIFEST).write_bytes(raw)
        digest = hashlib.sha512(raw).hexdigest()
        verify(destination, digest, target)
        return digest
    except BaseException:
        shutil.rmtree(destination)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    build = sub.add_parser("assemble")
    build.add_argument("directory", type=Path)
    build.add_argument("--target", required=True, choices=TARGETS)
    for name in ("helper", "package"):
        build.add_argument("--" + name, required=True, type=Path)
        build.add_argument("--" + name + "-sha512", required=True)
    check = sub.add_parser("verify")
    check.add_argument("directory", type=Path)
    check.add_argument("--sha512", required=True)
    check.add_argument("--target", choices=TARGETS)
    args = parser.parse_args()
    try:
        if args.action == "assemble":
            print("Trusted endpoint catalog SHA-512:", assemble(args.directory, args.target, args.helper,
                args.package, args.helper_sha512, args.package_sha512))
        else:
            data = verify(args.directory, args.sha512, args.target)
            print("Verified endpoint media:", data["target"], data["package"])
    except (OSError, ValueError, TypeError):
        parser.exit(1, "Endpoint media verification failed. Check target, files and independent digests.\n")


if __name__ == "__main__":
    main()
