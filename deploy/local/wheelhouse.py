"""Create and independently verify a target-specific offline Python wheel lock."""
import argparse
import hashlib
import re
from pathlib import Path

WHEEL = re.compile(r"([A-Za-z0-9_]+)-([A-Za-z0-9.]+)-(?:[0-9][A-Za-z0-9_]*-)?(?:[A-Za-z0-9_.]+-){2}[A-Za-z0-9_.]+\.whl")


def lock(directory):
    rows = []
    seen = set()
    for path in sorted(directory.iterdir()):
        if path.name == "requirements.lock":
            continue
        match = WHEEL.fullmatch(path.name)
        if not match or path.is_symlink() or not path.is_file() or path.stat().st_size > 100_000_000:
            raise ValueError("Unexpected wheelhouse entry.")
        name, version = match.groups()
        name = name.lower().replace("_", "-")
        if name in seen:
            raise ValueError("Multiple wheels for one distribution; use target-specific media.")
        seen.add(name)
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        rows.append(f"{name}=={version} --hash=sha256:{digest}")
    if not rows:
        raise ValueError("Empty wheelhouse.")
    return ("\n".join(sorted(rows))+"\n").encode()


def verify(directory, expected):
    path = directory / "requirements.lock"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 100_000:
        raise ValueError("Invalid wheel lock.")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected or raw != lock(directory):
        raise ValueError("Wheel media digest mismatch.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["lock", "verify"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--sha256")
    args = parser.parse_args()
    try:
        if args.action == "lock":
            raw = lock(args.directory)
            with (args.directory / "requirements.lock").open("xb") as stream:
                stream.write(raw)
            print(hashlib.sha256(raw).hexdigest())
        else:
            verify(args.directory, args.sha256)
            print("Wheel media verified.")
    except (OSError, ValueError):
        parser.exit(1, "Invalid wheel media. Do not install.\n")


if __name__ == "__main__":
    main()
