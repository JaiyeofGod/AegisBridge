"""Digest-bound, split native-runtime artifacts. Never downloads or installs."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
from pathlib import Path

TARGETS = {"linux/amd64", "linux/arm64", "windows/amd64", "windows/arm64",
           "macos/amd64", "macos/arm64"}
MAX_PART = 1024 ** 3
MAX_PARTS = 128
MAX_MANIFEST = 128 * 1024
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,100}")
DIGEST = re.compile(r"[0-9a-f]{128}")
CATALOG = "native-runtime.json"


def digest(path: Path) -> str:
    h = hashlib.sha512()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def regular(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Linked or nonregular media is prohibited")


def unique_pairs(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("Duplicate manifest key")
        data[key] = value
    return data


def root_directory(root: Path) -> None:
    if root.is_symlink() or getattr(root, "is_junction", lambda: False)() or not root.is_dir():
        raise ValueError("Media must be a regular directory")


def split(source: Path, output: Path, target: str, revision: str,
          part_size: int = MAX_PART) -> str:
    """Prepare a new media directory; caller must distribute digest independently."""
    regular(source)
    if (target not in TARGETS or not re.fullmatch(r"[0-9a-f]{40}", revision)
            or not NAME.fullmatch(source.name) or not 1 <= part_size <= MAX_PART):
        raise ValueError("Invalid target, revision, filename or part size")
    size = source.stat().st_size
    if not 0 < size <= part_size * MAX_PARTS:
        raise ValueError("Runtime archive exceeds the media limit")
    output.mkdir(mode=0o700, parents=False, exist_ok=False)
    parts = []
    total = hashlib.sha512()
    with source.open("rb") as stream:
        for i in range((size + part_size - 1) // part_size):
            name = f"runtime-{i:03d}.part"
            h = hashlib.sha512()
            remaining = min(part_size, size - i * part_size)
            count = remaining
            with (output / name).open("xb") as dest:
                while remaining:
                    block = stream.read(min(remaining, 1024 * 1024))
                    if not block:
                        raise ValueError("Source changed during split")
                    dest.write(block)
                    h.update(block)
                    total.update(block)
                    remaining -= len(block)
            parts.append({"name": name, "size": count, "sha512": h.hexdigest()})
        if stream.read(1):
            raise ValueError("Source changed during split")
    manifest = {"schema": 1, "target": target, "revision": revision,
                "artifact": source.name, "size": size, "sha512": total.hexdigest(),
                "parts": parts}
    raw = (json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n").encode()
    (output / CATALOG).write_bytes(raw)
    return hashlib.sha512(raw).hexdigest()


def read_catalog(root: Path, trusted: str, target: str) -> dict:
    root_directory(root)
    path = root / CATALOG
    regular(path)
    with path.open("rb") as stream:
        raw = stream.read(MAX_MANIFEST + 1)
    if (len(raw) > MAX_MANIFEST or not DIGEST.fullmatch(trusted)
            or hashlib.sha512(raw).hexdigest() != trusted):
        raise ValueError("Native media digest mismatch")
    data = json.loads(raw, object_pairs_hook=unique_pairs)
    if not isinstance(data, dict) or set(data) != {
        "schema", "target", "revision", "artifact", "size", "sha512", "parts"
    }:
        raise ValueError("Invalid native media catalog")
    if (type(data["schema"]) is not int or data["schema"] != 1
            or target not in TARGETS or data["target"] != target
            or not isinstance(data["revision"], str)
            or not re.fullmatch(r"[0-9a-f]{40}", data["revision"])
            or not isinstance(data["artifact"], str)
            or not NAME.fullmatch(data["artifact"])
            or not isinstance(data["sha512"], str) or not DIGEST.fullmatch(data["sha512"])
            or type(data["size"]) is not int or not 0 < data["size"] <= MAX_PART * MAX_PARTS
            or not isinstance(data["parts"], list) or not 1 <= len(data["parts"]) <= MAX_PARTS):
        raise ValueError("Invalid native media metadata")
    size = 0
    expected = {CATALOG}
    for i, part in enumerate(data["parts"]):
        if (not isinstance(part, dict) or set(part) != {"name", "size", "sha512"}
                or part["name"] != f"runtime-{i:03d}.part"
                or type(part["size"]) is not int or not 0 < part["size"] <= MAX_PART
                or not isinstance(part["sha512"], str) or not DIGEST.fullmatch(part["sha512"])):
            raise ValueError("Invalid native media part")
        expected.add(part["name"])
        size += part["size"]
    if size != data["size"] or {p.name for p in root.iterdir()} != expected:
        raise ValueError("Incomplete or unexpected native media")
    return data


def stage(root: Path, trusted: str, target: str, destination: Path) -> Path:
    """Reassemble verified bytes in a fresh private directory; no archive extraction."""
    data = read_catalog(root, trusted, target)
    destination.mkdir(mode=0o700, parents=False, exist_ok=False)
    temporary = destination / ".incomplete"
    final = destination / data["artifact"]
    total = hashlib.sha512()
    try:
        with temporary.open("xb") as out:
            for part in data["parts"]:
                path = root / part["name"]
                regular(path)
                h = hashlib.sha512()
                count = 0
                with path.open("rb") as src:
                    for block in iter(lambda: src.read(1024 * 1024), b""):
                        count += len(block)
                        if count > part["size"]:
                            raise ValueError("Unexpected native media part size")
                        h.update(block)
                        total.update(block)
                        out.write(block)
                if count != part["size"] or h.hexdigest() != part["sha512"]:
                    raise ValueError("Native media part does not match trusted catalog")
            if total.hexdigest() != data["sha512"]:
                raise ValueError("Native artifact digest mismatch")
            out.flush()
            os.fsync(out.fileno())
        os.chmod(temporary, 0o600)
        # A fresh private directory avoids replacement of an installed runtime.
        os.rename(temporary, final)
        return final
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    create = sub.add_parser("split")
    create.add_argument("source", type=Path)
    create.add_argument("output", type=Path)
    create.add_argument("--revision", required=True)
    verify = sub.add_parser("stage")
    verify.add_argument("source", type=Path)
    verify.add_argument("output", type=Path)
    verify.add_argument("--sha512", required=True)
    for p in (create, verify):
        p.add_argument("--target", choices=sorted(TARGETS), required=True)
    args = parser.parse_args()
    try:
        if args.action == "split":
            print(split(args.source, args.output, args.target, args.revision))
        else:
            print(stage(args.source, args.sha512, args.target, args.output))
    except (OSError, ValueError, TypeError, KeyError):
        parser.exit(1, "Native media preparation or verification failed.\n")


if __name__ == "__main__":
    main()
