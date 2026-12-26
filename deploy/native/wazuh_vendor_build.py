"""Connected disposable-builder acquisition of independently pinned vendor media.

No runtime download. The approved vendor script and every regular archive
member must match independent pins before offline OS dependencies are collected.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
import tempfile

from deploy.native.media import digest, regular, DIGEST, unique_pairs
from deploy.native.wazuh_install import prepare, host_target
from deploy.native.wazuh_dependencies import collect, extract_vendor_packages

URL = "https://packages.wazuh.com/4.14/wazuh-install.sh"


def verified_members(archive, manifest, pin):
    regular(manifest)
    if not DIGEST.fullmatch(pin) or digest(manifest) != pin or manifest.stat().st_size > 1024 * 1024:
        raise ValueError("Independent vendor member manifest mismatch")
    expected = json.loads(manifest.read_bytes(), object_pairs_hook=unique_pairs)
    if not isinstance(expected, dict) or not expected:
        raise ValueError("Missing expected archive members")
    seen = set()
    files = {}
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            name = member.name.rstrip("/")
            path = PurePosixPath(name)
            if (path.is_absolute() or ".." in path.parts or name != path.as_posix()
                    or name in seen or len(seen) > 10000):
                raise ValueError("Unsafe vendor archive member")
            seen.add(name)
            if member.isdir():
                continue
            if (not member.isfile() or name not in expected or member.size <= 0
                    or member.size > 2 * 1024 ** 3
                    or re.search(r"password|private|\.key$|\.pem$", name, re.I)):
                raise ValueError("Unexpected vendor data or private credentials")
            with tar.extractfile(member) as stream:
                files[name] = hashlib.file_digest(stream, "sha512").hexdigest()
    if files != expected:
        raise ValueError("Vendor archive does not match independently reviewed member pins")


def build(output, script_pin, manifest, manifest_pin):
    if os.geteuid() != 0 or not output.is_absolute() or output.parent.resolve() != output.parent:
        raise ValueError("Use a disposable connected build VM")
    if not DIGEST.fullmatch(script_pin):
        raise ValueError("Independent vendor assistant digest required")
    output.mkdir(mode=0o700, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="aegis-vendor-build-") as td:
        work = Path(td)
        script = work / "wazuh-install.sh"
        subprocess.run(["/usr/bin/curl", "--fail", "--silent", "--show-error",
                        "--proto", "=https", "--tlsv1.2", "--max-time", "120",
                        "--output", str(script), URL], check=True, timeout=140)
        if digest(script) != script_pin:
            raise ValueError("Vendor assistant pin mismatch")
        # This is a connected build VM only, after independent script approval.
        with (work / "download.log").open("xb") as log:
            subprocess.run(["/bin/bash", str(script), "-dw", "deb", "-da", host_target().split("/")[1]],
                           cwd=work, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                           check=True, timeout=3600,
                           env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8", "HOME": td})
        archive = work / "wazuh-offline.tar.gz"
        regular(archive)
        verified_members(archive, manifest, manifest_pin)
        vendor = output / "vendor"
        vendor.mkdir(mode=0o700)
        for name in ("wazuh-install.sh", "wazuh-offline.tar.gz"):
            shutil.copyfile(work / name, vendor / name)
            (vendor / name).chmod(0o600)
        vendor_pin = prepare(vendor, script_pin, digest(vendor / archive.name))
        packages = work / "packages"
        packages.mkdir()
        extract_vendor_packages(vendor, vendor_pin, packages)
    dependencies = output / "dependencies"
    dependency_pin = collect(dependencies, vendor, vendor_pin)
    for name, value in (("vendor.sha512", vendor_pin), ("dependencies.sha512", dependency_pin)):
        with (output / name).open("x") as handle:
            handle.write(value + "\n")
    print("Verified exact vendor packages and architecture-matched dependency closure")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--script-sha512", required=True)
    parser.add_argument("--member-manifest", required=True, type=Path)
    parser.add_argument("--manifest-sha512", required=True)
    parser.add_argument("--approved-disposable-builder", action="store_true", required=True)
    args = parser.parse_args()
    try:
        build(args.output, args.script_sha512, args.member_manifest, args.manifest_sha512)
    except (OSError, ValueError, KeyError, TypeError, tarfile.TarError, subprocess.SubprocessError):
        parser.exit(1, "Vendor acquisition failed; no unverified media accepted.\n")


if __name__ == "__main__":
    main()
