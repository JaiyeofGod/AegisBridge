"""Assemble a local offline runtime kit from an independently authenticated package catalog."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

from deploy.local import offline_bundle, runtime_setup


def assemble(source, catalog, trusted_digest, output, target):
    if catalog.is_symlink() or not catalog.is_file() or catalog.stat().st_size > 65536:
        raise ValueError("Invalid package catalog.")
    raw = catalog.read_bytes()
    if len(raw) > 65536 or hashlib.sha512(raw).hexdigest() != trusted_digest:
        raise ValueError("Independent package catalog SHA-512 mismatch.")
    if source.is_symlink() or not source.is_dir() or output.exists() or output.is_symlink():
        raise ValueError("New destination and regular source required.")
    output.mkdir(mode=0o700)
    try:
        manifest = output / "runtime.json"
        manifest.write_bytes(raw)
        data = runtime_setup.read_manifest(output, trusted_digest, expected=target)
        runtime_setup.stage(source, output, data)
        # Every staged byte was verified; no download or installer execution.
        if set(p.name for p in output.iterdir()) != {"runtime.json", *data["files"]}:
            raise ValueError("Unexpected package files.")
        return {"target": target, "packages": len(data["files"]), "sha512": offline_bundle.sha512(manifest)}
    except BaseException:
        shutil.rmtree(output)
        raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--catalog", type=Path, required=True)
    p.add_argument("--sha512", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--target", choices=["windows/amd64", "macos/amd64", "macos/arm64", "linux/amd64"], required=True)
    args = p.parse_args()
    try:
        print(json.dumps(assemble(args.source, args.catalog, args.sha512, args.output, args.target)))
    except (ValueError, OSError, KeyError, TypeError):
        p.exit(1, "Runtime media assembly failed. No installation attempted.\n")


if __name__ == "__main__":
    main()
