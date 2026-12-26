"""Create an integrated, notarized and stapled macOS native disk image locally."""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile
import zipfile

from deploy.native import media, release

HOST = ("aegisbridge-native-setup", "native-macos-vm")
NOTICE = (b"Production candidate. Verify independent release signature and platform publisher "
          b"signature before installation.\n")
MAX_IMAGE = 2 * 1024 ** 3


def payload(source, runtime, pin, target, revision, destination):
    names = release.host_files(source, target)
    if target not in {"macos/amd64", "macos/arm64"}:
        raise ValueError("macOS target required")
    catalog = media.read_catalog(runtime, pin, target)
    if catalog["revision"] != revision:
        raise ValueError("Wrong runtime revision")
    destination.mkdir(mode=0o700, exist_ok=False)
    for name in names:
        shutil.copyfile(source / name, destination / name)
        (destination / name).chmod(0o755)
    parts = destination / "media"
    parts.mkdir()
    for name in [media.CATALOG, *(p["name"] for p in catalog["parts"])]:
        media.regular(runtime / name)
        shutil.copyfile(runtime / name, parts / name)
    with tempfile.TemporaryDirectory(prefix="aegis-dmg-verify-") as temp:
        media.stage(parts, pin, target, Path(temp) / "verified")
    (destination / "native-digest.txt").write_bytes((pin + "\n").encode("ascii"))
    (destination / "NOTICE.txt").write_bytes(NOTICE)


def create_image(root, output):
    if output.suffix != ".dmg" or output.exists() or output.is_symlink():
        raise ValueError("Choose a new .dmg output")
    subprocess.run(["/usr/bin/hdiutil", "create", "-srcfolder", str(root),
                    "-volname", "AegisBridge", "-format", "UDZO", str(output)],
                   check=True, timeout=1800)
    media.regular(output)
    if not 0 < output.stat().st_size < MAX_IMAGE:
        raise ValueError("Disk image exceeds GitHub release asset limit")


@contextmanager
def mounted(image):
    media.regular(image)
    with tempfile.TemporaryDirectory(prefix="aegis-dmg-mount-") as d:
        point = Path(d) / "volume"
        point.mkdir()
        subprocess.run(["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse",
                        "-noautoopen", "-mountpoint", str(point), str(image)],
                       check=True, timeout=180)
        try:
            yield point
        finally:
            subprocess.run(["/usr/bin/hdiutil", "detach", str(point)], check=True, timeout=120)


def check_tree(root, archive):
    """Compare all payload bytes and executable permissions with the signed ZIP."""
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        required = set(HOST) | {"native-digest.txt", "NOTICE.txt", "media/" + media.CATALOG}
        if len(names) != len(set(names)) or not required <= set(names):
            raise ValueError("Incomplete or duplicate integrated archive")
        for name in names:
            if name not in required and not re.fullmatch(r"media/runtime-[0-9]{3}\.part", name):
                raise ValueError("Unexpected integrated archive entry")
        visible = set()
        for path in root.iterdir():
            # hdiutil/HFS may create these system-managed directories.
            if path.name in {".fseventsd", ".Spotlight-V100", ".Trashes"} and path.is_dir() and not path.is_symlink():
                continue
            if path.name == "media":
                media.root_directory(path)
                visible.update("media/" + p.name for p in path.iterdir())
            else:
                visible.add(path.name)
        if visible != set(names):
            raise ValueError("Disk image payload mismatch")
        for name in names:
            path = root / name
            media.regular(path)
            if platform.system() == "Darwin" and name in HOST and not path.stat().st_mode & 0o111:
                raise ValueError("Disk image executable permissions missing")
            info = bundle.getinfo(name)
            if path.stat().st_size != info.file_size:
                raise ValueError("Disk image and integrated archive differ")
            with bundle.open(info) as src:
                if hashlib.file_digest(src, "sha512").hexdigest() != media.digest(path):
                    raise ValueError("Disk image and integrated archive differ")


def publisher(path, team):
    if not re.fullmatch(r"[A-Z0-9]{10}", team):
        raise ValueError("Trusted Developer ID team required")
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(path)], check=True, timeout=120)
    result = subprocess.run(["/usr/bin/codesign", "-dv", "--verbose=4", str(path)],
                            check=True, capture_output=True, text=True, timeout=120)
    lines = result.stderr.splitlines()
    if "TeamIdentifier=" + team not in lines or not any(line.startswith("Authority=Developer ID Application:") for line in lines):
        raise ValueError("Unexpected Developer ID publisher")


def verify(image, archive, team):
    publisher(image, team)
    subprocess.run(["/usr/bin/xcrun", "stapler", "validate", str(image)], check=True, timeout=120)
    subprocess.run(["/usr/sbin/spctl", "--assess", "--type", "open", "--context",
                    "context:primary-signature", str(image)], check=True, timeout=120)
    with mounted(image) as root:
        check_tree(root, archive)
        for name in HOST:
            publisher(root / name, team)


def build(source, runtime, pin, target, revision, output, identity, team, profile):
    if platform.system() != "Darwin" or target != "macos/" + {"x86_64": "amd64", "arm64": "arm64"}.get(platform.machine(), ""):
        raise ValueError("Build on the matching macOS signing workstation")
    if not re.fullmatch(r"[0-9A-Fa-f]{40}", identity) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", profile):
        raise ValueError("Existing signing identity and local notary keychain profile required")
    for name in release.host_files(source, target):
        publisher(source / name, team)
    with tempfile.TemporaryDirectory(prefix="aegis-dmg-") as d:
        root = Path(d) / "payload"
        payload(source, runtime, pin, target, revision, root)
        create_image(root, output)
        subprocess.run(["/usr/bin/codesign", "--sign", identity, "--timestamp", "--identifier",
                        "org.aegisbridge.native.disk-image", str(output)], check=True, timeout=300)
        result = subprocess.check_output(["/usr/bin/xcrun", "notarytool", "submit", str(output),
                                          "--keychain-profile", profile, "--wait", "--output-format", "json"], timeout=3600)
        if json.loads(result).get("status") != "Accepted":
            raise ValueError("Apple notarization not accepted")
        subprocess.run(["/usr/bin/xcrun", "stapler", "staple", str(output)], check=True, timeout=300)
        # Compare the *final* stapled image with the same payload used by production assembly.
        archive = Path(d) / "reference.zip"
        release.package(runtime, pin, target, revision, archive, Path(d) / "verified", source, True)
        verify(output, archive, team)
    print(media.digest(output))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    cmds = p.add_subparsers(dest="action", required=True)
    b = cmds.add_parser("build")
    for name in ("source", "runtime", "output"):
        b.add_argument(name, type=Path)
    for name in ("sha512", "target", "revision", "identity", "team", "notary-profile"):
        b.add_argument("--" + name, required=True)
    b.add_argument("--approved-signing-workstation", action="store_true", required=True)
    v = cmds.add_parser("verify")
    v.add_argument("image", type=Path)
    v.add_argument("archive", type=Path)
    v.add_argument("--team", required=True)
    a = p.parse_args()
    try:
        if a.action == "build":
            build(a.source, a.runtime, a.sha512, a.target, a.revision, a.output, a.identity, a.team, a.notary_profile)
        else:
            verify(a.image, a.archive, a.team)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, zipfile.BadZipFile):
        p.exit(1, "macOS distribution validation failed; do not publish.\n")


if __name__ == "__main__":
    main()
