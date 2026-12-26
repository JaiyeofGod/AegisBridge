"""Stage and apply a pinned same-series Wazuh patch upgrade to a CLONED VM.

Never upgrade a running production VM in place. The old disk snapshot is the
rollback boundary, not a package downgrade. Config conflicts fail closed.
Only locally approved 4.14.12 vendor media and matching OS packages are used.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import os

from deploy.native.wazuh_install import require_vm, VERSION
from deploy.native.wazuh_dependencies import extract_vendor_packages, verify, package_info, CATALOG
from deploy.native.wazuh_recovery import backup, versions, stop, start, PACKAGES

ORDER = ("wazuh-indexer", "wazuh-manager", "filebeat", "wazuh-dashboard")
CENTRAL = tuple(x for x in ORDER if x != "filebeat")


def plan(current, proposed):
    if set(current) != set(PACKAGES) or set(proposed) != set(PACKAGES):
        raise ValueError("Incomplete package identity")
    if len({current[x] for x in CENTRAL}) != 1 or len({proposed[x] for x in CENTRAL}) != 1:
        raise ValueError("Central package versions must be consistent")
    prev = re.fullmatch(r"4\.14\.(\d+)-1", current[CENTRAL[0]])
    new = re.fullmatch(r"4\.14\.(\d+)-1", proposed[CENTRAL[0]])
    if not prev or not new or proposed[CENTRAL[0]] != VERSION + "-1" or int(prev[1]) >= int(new[1]):
        raise ValueError("Only a forward, approved 4.14 patch upgrade is supported")
    if current["filebeat"] != proposed["filebeat"]:
        raise ValueError("Filebeat version change requires a separately reviewed migration")
    return [name for name in ORDER if current[name] != proposed[name]]


def candidate_upgrade(vendor, vendor_pin, dependencies, dependency_pin, work, apply=False):
    require_vm()
    if not work.is_absolute() or work.parent.resolve() != work.parent:
        raise ValueError("Canonical private upgrade directory required")
    work.mkdir(mode=0o700, exist_ok=False)
    package_dir = work / "vendor"
    package_dir.mkdir(mode=0o700)
    packages = extract_vendor_packages(vendor, vendor_pin, package_dir)
    dep_dir = work / "dependencies"
    dep_dir.mkdir(mode=0o700)
    names = verify(dependencies, dependency_pin)
    for name in [*names, CATALOG]:
        with (dependencies / name).open("rb") as source, (dep_dir / name).open("xb") as target:
            shutil.copyfileobj(source, target)
    verify(dep_dir, dependency_pin)
    before = versions()
    after = {name: package_info(path)["Version"] for name, path in packages.items()}
    ordered = plan(before, after)
    deps = [str((dep_dir / name).resolve()) for name in names]
    base = ["/usr/bin/apt-get", "--no-remove", "--no-install-recommends",
            "-o", "Acquire::Retries=0",
            "-o", "Dir::Etc::sourcelist=/dev/null", "-o", "Dir::Etc::sourceparts=-",
            "-o", "Dir::State::lists=/nonexistent"]
    subprocess.run([*base, "-s", "install", *deps, *map(str, packages.values())],
                   check=True, timeout=180)
    journal = work / "plan.json"
    result = {"schema": 1, "before": before, "after": after, "order": ordered, "state": "preflight-passed"}
    def record(state):
        result["state"] = state
        data = (json.dumps(result, sort_keys=True) + "\n").encode()
        path = journal.with_suffix(".pending")
        with path.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        path.chmod(0o600)
        os.replace(path, journal)
    record("preflight-passed")
    if not apply:
        print("Offline candidate package preflight passed. No installed package was changed.")
        return
    # The caller must have cloned the powered-off source VM. An old-version
    # cold backup gives a second recovery path without attempting a downgrade.
    result["old_state_sha512"] = backup(work / "old-state")
    record("backup-complete")
    policy = Path("/usr/sbin/policy-rc.d")
    if policy.exists() or policy.is_symlink():
        raise ValueError("Existing service policy requires administrator review")
    fd = os.open(policy, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o755)
    with os.fdopen(fd, "w") as stream:
        stream.write("#!/bin/sh\nexit 101\n")
    try:
        stop()
        env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8", "DEBIAN_FRONTEND": "noninteractive"}
        # Preserve prior configurations. Vendor defaults remain in dpkg-dist
        # if changed; candidate is not accepted if a migration is required.
        for name in ordered:
            record("upgrading-" + name)
            subprocess.run([*base, "-y", "-o", "Dpkg::Options::=--force-confold",
                            "install", *deps, str(packages[name])], env=env, check=True, timeout=1800)
            stop()
        if versions() != after:
            raise ValueError("Installed versions did not match the candidate plan")
        for root in (Path("/etc/wazuh-indexer"), Path("/etc/wazuh-dashboard"),
                     Path("/etc/filebeat"), Path("/var/ossec/etc")):
            if any(root.rglob("*.dpkg-dist")) or any(root.rglob("*.dpkg-new")):
                record("configuration-review-required")
                raise ValueError("Vendor configuration changed; candidate remains stopped")
        from deploy.local.wazuh import hardened_enrollment_ciphers
        config = Path("/var/ossec/etc/ossec.conf")
        original = config.read_text()
        try:
            hardened = hardened_enrollment_ciphers(original)
        except ValueError:
            record("configuration-review-required")
            raise
        if hardened != original:
            config.write_text(hardened)
        record("packages-installed")
    finally:
        policy.unlink()
    start()
    record("candidate-services-active")
    print("Candidate services active. Verify TLS, reader permissions and agent telemetry before accepting it.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vendor", type=Path, required=True)
    parser.add_argument("--vendor-sha512", required=True)
    parser.add_argument("--dependencies", type=Path, required=True)
    parser.add_argument("--dependency-sha512", required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--approved-cloned-vm", action="store_true", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        candidate_upgrade(args.vendor, args.vendor_sha512, args.dependencies,
                          args.dependency_sha512, args.work, args.apply)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        parser.exit(1, "Candidate upgrade not accepted. Preserve the old VM disk and private journal; do not downgrade packages.\n")


if __name__ == "__main__":
    main()
