"""Local cloned-VM real-package acceptance with no telemetry or secret export."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import ssl
import subprocess
import time

from deploy.native.live import private_json
from deploy.native.wazuh_reader import verify_reader, request
from deploy.native.wazuh_install import require_vm, VERSION
from deploy.native.reader_media import NAME
from deploy.native.wazuh_recovery import backup, restore, versions
from deploy.native.wazuh_upgrade import candidate_upgrade


def check(reader, ca, marker):
    data = private_json(reader, ("username", "password", "ca_sha256", "indexer_host"))
    if hashlib.sha256(ca.read_bytes()).hexdigest() != data["ca_sha256"]:
        raise ValueError("CA pin mismatch")
    if not NAME.fullmatch(data["username"]):
        raise ValueError("Provisioned restricted reader required")
    host = data["indexer_host"]
    if host not in {"wazuh.indexer", "127.0.0.1"}:
        raise ValueError("Expected loopback indexer")
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.load_verify_locations(str(ca))
    for _ in range(60):
        try:
            verify_reader(tls, data, host)
            status, result = request(tls, data, "POST", "/wazuh-alerts*/_search",
                                     {"size": 0, "query": {"ids": {"values": [marker]}}}, host=host)
            total = result.get("hits", {}).get("total", 0)
            if isinstance(total, dict):
                total = total.get("value", 0)
            if status == 200 and total == 1:
                return
        except (OSError, ValueError, http.client.HTTPException):
            pass
        time.sleep(5)
    raise ValueError("Restricted telemetry or existing acceptance alert unavailable")


def execute(work, reader, ca, marker, vendor, vendor_pin, dependencies, dependency_pin):
    require_vm()
    if not work.is_absolute() or work.parent.resolve() != work.parent:
        raise ValueError("Canonical private acceptance directory required")
    if not 1 <= len(marker) <= 512:
        raise ValueError("Existing disposable acceptance alert ID required")
    work.mkdir(mode=0o700, exist_ok=False)
    before = versions()
    check(reader, ca, marker)
    pin = backup(work / "backup")
    restore(work / "backup", pin, work / "restore")
    if versions() != before:
        raise ValueError("Restore did not retain exact package versions")
    check(reader, ca, marker)
    candidate_upgrade(vendor, vendor_pin, dependencies, dependency_pin, work / "upgrade", True)
    check(reader, ca, marker)
    after = versions()
    if before == after or any(after.get(name) != VERSION + "-1" for name in ("wazuh-indexer", "wazuh-manager", "wazuh-dashboard")):
        raise ValueError("Exact cross-version upgrade did not occur")
    record = {"schema": 1, "before": before, "after": after, "same_version_restore": True,
              "candidate_upgrade": True, "restricted_telemetry_preserved": True}
    fd = os.open(work / "acceptance.json", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(record, stream, sort_keys=True)
    print("PASS real package backup, restore, forward upgrade and preserved restricted alert")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "reader", "ca", "vendor", "dependencies"):
        p.add_argument("--" + name, type=Path, required=True)
    for name in ("marker", "vendor-sha512", "dependency-sha512"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--approved-cloned-vm", action="store_true", required=True)
    args = p.parse_args()
    try:
        execute(args.work, args.reader, args.ca, args.marker, args.vendor, args.vendor_sha512,
                args.dependencies, args.dependency_sha512)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        p.exit(1, "Real-package acceptance failed; retain the original VM and private candidate.\n")


if __name__ == "__main__":
    main()
