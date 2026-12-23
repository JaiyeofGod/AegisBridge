"""Run a pre-acquired Trivy image with no network against a read-only image archive or source export."""
import argparse
import hashlib
import json
import os
import sys
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from deploy.local import assurance, offline_bundle

IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
MAX_DB = 2 * 1024**3
MAX_OUTPUT = assurance.MAX_IMPORT


def digest_file(path, limit):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("Invalid or oversized scan input.")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def scan_command(image_id, source, cache, kind, report_format="json"):
    if not IMAGE_ID.fullmatch(image_id) or kind not in ("fs", "image") or report_format not in ("json", "cyclonedx"):
        raise ValueError("Use the independently verified immutable scanner image ID.")
    for path in (source, cache):
        if any(c in str(path) for c in (",", "\n", "\r")):
            raise ValueError("Unsupported mount path.")
    return ["run", "--rm", "--pull=never", "--network=none", "--read-only",
            "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=256",
            "--memory=3g", "--cpus=2",
            *(["--user", f"{os.getuid()}:{os.getgid()}"] if sys.platform.startswith("linux") else []),
            "--env", "HOME=/tmp", "--tmpfs", "/tmp:rw,nosuid,nodev,size=512m",
            "--mount", f"type=bind,src={source},dst=/input,readonly",
            "--mount", f"type=bind,src={cache},dst=/cache",
            "--entrypoint", "trivy", image_id, kind, "--cache-dir", "/cache",
            "--skip-db-update", "--skip-java-db-update", "--skip-check-update",
            "--offline-scan", "--scanners", "vuln", "--format", report_format,
            *(["--input", "/input"] if kind == "image" else ["/input"])]


def scan(docker, image_id, source, db, db_hash, meta_hash, output, kind, *, report_format="json", source_hash=None):
    if not IMAGE_ID.fullmatch(image_id) or kind not in ("fs", "image"):
        raise ValueError("Invalid scanner image ID or scope.")
    if source.is_symlink() or db.is_symlink() or output.exists() or output.is_symlink():
        raise ValueError("Use nonlinked inputs and a new output path.")
    source, db = source.resolve(), db.resolve()
    if (kind == "fs" and not source.is_dir()) or (kind == "image" and not source.is_file()):
        raise ValueError("Source export directory or image archive required.")
    if output.resolve().is_relative_to(source) or output.resolve().is_relative_to(db):
        raise ValueError("Report must be outside inputs.")
    if kind == "fs":
        # Explicit disposable export only: never a working tree, installed workspace or customer data.
        for path in source.rglob("*"):
            if path.is_symlink() or path.name in (".git", ".env", ".aegisbridge"):
                raise ValueError("Use a sanitized source export without links or local credentials.")
    if kind == "image" and (not source_hash or digest_file(source, 100 * 1024**3) != source_hash):
        raise ValueError("Independent image archive SHA-256 required.")
    database, metadata = db / "trivy.db", db / "metadata.json"
    if digest_file(database, MAX_DB) != db_hash or digest_file(metadata, 1024**2) != meta_hash:
        raise ValueError("Independent database digest mismatch.")
    if json.loads(docker.run("image", "inspect", image_id))[0]["Id"] != image_id:
        raise ValueError("Scanner image ID mismatch.")
    with tempfile.TemporaryDirectory(prefix="aegis-offline-scan-") as temporary:
        cache = Path(temporary) / "cache"
        (cache / "db").mkdir(parents=True)
        for path in (database, metadata):
            shutil.copyfile(path, cache / "db" / path.name)
        if digest_file(cache / "db/trivy.db", MAX_DB) != db_hash or digest_file(cache / "db/metadata.json", 1024**2) != meta_hash:
            raise ValueError("Database changed while staging.")
        raw = docker.run(*scan_command(image_id, source, cache, kind, report_format)).encode()
        if kind == "image" and digest_file(source, 100 * 1024**3) != source_hash:
            raise ValueError("Image archive changed during scan.")
        if not raw or len(raw) > MAX_OUTPUT:
            raise ValueError("Empty or oversized scanner output.")
        probe = Path(temporary) / "scan.json"
        probe.write_bytes(raw)
        digest = assurance.sha(raw)
        if report_format == "cyclonedx":
            data = json.loads(raw)
            if (not isinstance(data, dict) or data.get("bomFormat") != "CycloneDX"
                    or not isinstance(data.get("specVersion"), str) or not isinstance(data.get("components"), list)
                    or not data["components"] or len(data["components"]) > 100_000
                    or any(not isinstance(c, dict) or not isinstance(c.get("name"), str) for c in data["components"])):
                raise ValueError("Malformed or empty image SBOM.")
            count = len(data["components"])
        else:
            rows, _ = assurance.read_scan(probe, digest, kind)
            count = len(rows)
        with output.open("xb") as stream:
            stream.write(raw)
        return digest, count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scanner-image-id", required=True)
    parser.add_argument("--kind", choices=["fs", "image"], required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--db", type=Path, required=True, help="Directory containing verified trivy.db and metadata.json")
    parser.add_argument("--db-sha256", required=True)
    parser.add_argument("--metadata-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--format", choices=["json", "cyclonedx"], default="json")
    parser.add_argument("--image-sha256", help="Independent archive SHA-256, required for image scans.")
    args = parser.parse_args()
    try:
        digest, count = scan(offline_bundle.LocalDocker(), args.scanner_image_id, args.source,
                             args.db, args.db_sha256, args.metadata_sha256, args.output, args.kind,
                             report_format=args.format, source_hash=args.image_sha256)
        print(f"Local {args.format} scan completed; records: {count}; report SHA-256: {digest}")
        print("Review database freshness, scanner coverage and findings. No clean-security certification.")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        parser.exit(1, "Offline scan failed; no verified clean result claimed. Check local scanner image, database and input.\n")


if __name__ == "__main__":
    main()

