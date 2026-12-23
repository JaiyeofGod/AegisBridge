"""Real network-disabled scan of a CI-built application image; no host/customer data."""
import json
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
    docker("run", "--rm", "--mount", f"type=bind,src={cache},dst=/cache", "--entrypoint", "trivy",
           SCANNER, "image", "--cache-dir", "/cache", "--download-db-only")
    client = offline_bundle.LocalDocker()
    image_id = json.loads(client.run("image", "inspect", SCANNER))[0]["Id"]
    db = cache/"db"
    db_hash = offline_scan.digest_file(db/"trivy.db", offline_scan.MAX_DB)
    metadata_hash = offline_scan.digest_file(db/"metadata.json", 1024**2)
    docker("build", "-f", "deploy/local/Dockerfile", "-t", "aegisbridge-web:scan-ci", ".")
    archive = root/"web.tar"
    docker("save", "-o", str(archive), "aegisbridge-web:scan-ci")
    archive_hash = offline_scan.digest_file(archive, 100*1024**3)
    reports = {}
    for fmt in ("json", "cyclonedx"):
        report = root/f"{fmt}.json"
        reports[fmt] = offline_scan.scan(client, image_id, archive, db, db_hash, metadata_hash,
                                     report, "image", report_format=fmt, source_hash=archive_hash)
        if fmt == "cyclonedx":
            names = {row["name"] for row in json.loads(report.read_bytes())["components"]}
            assert {"busybox", "musl"}.issubset(names), "Final image OS packages missing"
    print("PASS real offline Trivy vulnerability scan and final web image CycloneDX inventory")
    print(json.dumps({"archive_sha256":archive_hash,"db_sha256":db_hash,"reports":reports}))
