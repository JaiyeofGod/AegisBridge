"""Real network-disabled scan of a CI-built application image; no host/customer data."""
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import tempfile

from deploy.local import offline_bundle, offline_scan

SCANNER = "ghcr.io/aquasecurity/trivy:0.74.0@sha256:ee940acbf1f58ebadb42d01434ce4609530bf1b52536afbd1eee66cd7123c5c9"

def docker(*args):
    subprocess.run(["docker", *args], check=True)

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    cache = root / "cache"
    cache.mkdir()
    docker("pull", SCANNER)
    docker("run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}", "--env", "HOME=/tmp", "--mount", f"type=bind,src={cache},dst=/cache", "--entrypoint", "trivy",
           SCANNER, "image", "--cache-dir", "/cache", "--download-db-only")
    client = offline_bundle.LocalDocker()
    image_id = json.loads(client.run("image", "inspect", SCANNER))[0]["Id"]
    db = cache/"db"
    db_hash = offline_scan.digest_file(db/"trivy.db", offline_scan.MAX_DB)
    metadata_hash = offline_scan.digest_file(db/"metadata.json", 1024**2)
    output = Path(os.environ["RUNNER_TEMP"])/"image-assurance"
    output.mkdir()
    for name, dockerfile, expected in (
        ("web", "deploy/local/Dockerfile", {"busybox", "musl"}),
        ("api", "apps/api/Dockerfile", {"libc6"}),
    ):
        tag = f"aegisbridge-{name}:scan-ci"
        docker("build", "-f", dockerfile, "-t", tag, ".")
        archive = root/f"{name}.tar"
        docker("save", "-o", str(archive), tag)
        archive_hash = offline_scan.digest_file(archive, 100*1024**3)
        reports = {}
        for fmt in ("json", "cyclonedx"):
            report = output/f"{name}-{fmt}.json"
            try:
                reports[fmt] = offline_scan.scan(client, image_id, archive, db, db_hash, metadata_hash,
                                             report, "image", report_format=fmt, source_hash=archive_hash)
            except subprocess.CalledProcessError as exc:
                # Only disposable build images are scanned here, never operator data.
                print(exc.stderr[-4000:] if exc.stderr else "Scanner provided no diagnostic.")
                raise
            if fmt == "cyclonedx":
                names = {row["name"] for row in json.loads(report.read_bytes())["components"]}
                assert expected.issubset(names), "Final image OS packages missing"
        findings = [row for section in json.loads((output/f"{name}-json.json").read_bytes())["Results"]
                    for row in section.get("Vulnerabilities") or []]
        severity = dict(Counter(row["Severity"] for row in findings))
        fixable = dict(Counter(row["Severity"] for row in findings if row.get("FixedVersion")))
        manifest = {"severity": severity, "fixable": fixable, "archive_sha256":archive_hash,"db_sha256":db_hash,"metadata_sha256":metadata_hash,
                    "scanner_id":image_id,"reports":reports}
        (output/f"{name}-manifest.json").write_text(json.dumps(manifest, indent=2)+"\n")
        print(f"PASS real offline Trivy scan and final {name} image CycloneDX inventory")
        print(json.dumps(manifest))
        archive.unlink()
