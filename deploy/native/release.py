"""Build a preview release asset from digest-verified split media."""
import argparse
import hashlib
import json
from pathlib import Path
import zipfile

from deploy.native.media import read_catalog, stage


def package(media, pin, target, revision, output, verification):
    data = read_catalog(media, pin, target)
    if data["revision"] != revision:
        raise ValueError("Media revision mismatch")
    stage(media, pin, target, verification)
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as bundle:
        for file in sorted(media.iterdir()):
            bundle.write(file, file.name)
        bundle.writestr("native-digest.txt", pin + "\n")
        bundle.writestr("NOTICE.txt", "Development preview. Independently verify the digest. "
                         "Not a signed production installer.\n")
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
    args = parser.parse_args()
    print(package(args.media, args.sha512, args.target, args.revision, args.output, args.verification))


if __name__ == "__main__":
    main()
