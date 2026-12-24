"""Build a preview release asset from digest-verified split media."""
import argparse
import hashlib
import json
from pathlib import Path
import zipfile

from deploy.native.media import read_catalog, stage, regular, root_directory


def host_files(host, target):
    root_directory(host)
    names = {"aegisbridge-native-setup.exe"} if target.startswith("windows/") else {"aegisbridge-native-setup"}
    if target.startswith("macos/"):
        names.add("native-macos-vm")
    if {p.name for p in host.iterdir()} != names:
        raise ValueError("Unexpected or incomplete host setup files")
    for name in names:
        regular(host / name)
    return sorted(names)


def package(media, pin, target, revision, output, verification, host=None, production=False):
    if production and host is None:
        raise ValueError("Production bundle requires platform-signed host payload")
    data = read_catalog(media, pin, target)
    if data["revision"] != revision:
        raise ValueError("Media revision mismatch")
    files = host_files(host, target) if host is not None else []
    stage(media, pin, target, verification)
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as bundle:
        for file in sorted(media.iterdir()):
            bundle.write(file, "media/" + file.name if host is not None else file.name)
        for name in files:
            bundle.write(host / name, name)
        bundle.writestr("native-digest.txt", pin + "\n")
        notice = ("Production candidate. Verify independent release signature and platform publisher "
                  "signature before installation.\n" if production else
                  "Development preview. Independently verify the digest. Not a signed production installer.\n")
        bundle.writestr("NOTICE.txt", notice)
    if output.stat().st_size >= 2 * 1024 ** 3:
        raise ValueError("Release ZIP exceeds the GitHub asset limit; distribute split media instead")
    with output.open("rb") as stream:
        return hashlib.file_digest(stream, "sha512").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("media", "output", "verification"):
        parser.add_argument(name, type=Path)
    for name in ("sha512", "target", "revision"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--host", type=Path)
    parser.add_argument("--production", action="store_true")
    args = parser.parse_args()
    print(package(args.media, args.sha512, args.target, args.revision, args.output, args.verification, args.host, args.production))


if __name__ == "__main__":
    main()
