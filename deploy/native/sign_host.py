"""Publisher-sign reviewed host payloads on a trusted local signing workstation.

Requires existing platform signing identities; never creates or exports keys.
The owner submits the signed macOS archive for notarization separately.
"""
import argparse
import platform
from pathlib import Path
import re
import shutil
import subprocess
import zipfile
import tempfile
import json

from deploy.native import release, media
from deploy.native.setup import target


def sign(source, destination, identity, tool, timestamp=None, notary_profile=None):
    selected = target(platform.system(), platform.machine())
    names = release.host_files(source, selected)
    if selected.startswith("windows/"):
        if not re.fullmatch(r"[0-9A-Fa-f]{40}", identity) or not tool.is_absolute() or not tool.is_file():
            raise ValueError("Existing Windows publisher certificate and Windows SDK signtool required")
        if timestamp is None or not re.fullmatch(r"https://[A-Za-z0-9.-]+(?:/[A-Za-z0-9._/-]*)?", timestamp):
            raise ValueError("Explicit trusted HTTPS timestamp server required")
    elif selected.startswith("macos/"):
        if not re.fullmatch(r"[0-9A-Fa-f]{40}", identity) or tool != Path("/usr/bin/codesign"):
            raise ValueError("Existing Developer ID identity SHA-1 and system codesign required")
        if not notary_profile or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", notary_profile):
            raise ValueError("Existing local Apple notarytool keychain profile required")
    else:
        raise ValueError("Linux binaries are bound by the independently signed release catalog")
    destination.mkdir(mode=0o700, exist_ok=False)
    for name in names:
        output = destination / name
        shutil.copy2(source / name, output)
        if selected.startswith("windows/"):
            subprocess.run([str(tool), "sign", "/sha1", identity, "/fd", "SHA256", "/tr", timestamp,
                            "/td", "SHA256", str(output)], check=True, timeout=300)
            subprocess.run([str(tool), "verify", "/pa", "/all", str(output)], check=True, timeout=120)
        else:
            args = [str(tool), "--force", "--options", "runtime", "--timestamp", "--sign", identity]
            if name == "native-macos-vm":
                args += ["--entitlements", str(Path(__file__).with_name("macos_vm.entitlements"))]
            subprocess.run([*args, str(output)], check=True, timeout=300)
            subprocess.run([str(tool), "--verify", "--strict", str(output)], check=True, timeout=120)
        print(name + " SHA512 " + media.digest(output))
    if selected.startswith("macos/"):
        with tempfile.TemporaryDirectory(prefix="aegis-notary-") as tmp:
            archive = Path(tmp) / "signed-host.zip"
            subprocess.run(["/usr/bin/ditto", "-c", "-k", str(destination), str(archive)],
                           check=True, timeout=120)
            result = subprocess.check_output(["/usr/bin/xcrun", "notarytool", "submit", str(archive),
                                              "--keychain-profile", notary_profile, "--wait", "--output-format", "json"],
                                             timeout=3600)
            if json.loads(result).get("status") != "Accepted":
                raise ValueError("Apple notarization not accepted")
        # Bare CLI binaries cannot contain a stapled ticket. Gatekeeper policy
        # is checked again on the physical host and by the publication gate.
        for name in names:
            subprocess.run(["/usr/sbin/spctl", "--assess", "--type", "execute", str(destination / name)],
                           check=True, timeout=120)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("destination", type=Path)
    p.add_argument("--identity", required=True)
    p.add_argument("--tool", type=Path, required=True)
    p.add_argument("--timestamp")
    p.add_argument("--notary-profile")
    p.add_argument("--approved-signing-workstation", action="store_true", required=True)
    args = p.parse_args()
    try:
        sign(args.source, args.destination, args.identity, args.tool, args.timestamp, args.notary_profile)
    except (OSError, ValueError, subprocess.SubprocessError):
        p.exit(1, "Publisher signing failed; no production acceptance claimed.\n")


if __name__ == "__main__":
    main()
