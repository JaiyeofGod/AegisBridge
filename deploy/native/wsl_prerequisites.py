"""Explicit offline installation of an independently approved Microsoft WSL MSI.

Windows optional features need an offline component store matching the OS build.
No internet download, automatic reboot, or host feature enablement by default.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import subprocess

from deploy.native.media import DIGEST, digest, regular

SIGNATURE = r"""
$ErrorActionPreference = 'Stop'
$signature = Get-AuthenticodeSignature -LiteralPath $env:AEGIS_WSL_MSI
if ($signature.Status -ne 'Valid' -or
    $signature.SignerCertificate.Subject -notmatch '(^|,\s*)O=Microsoft Corporation(,|$)') {
    exit 1
}
"""


def verify(msi, pin):
    if platform.system() != "Windows" or not DIGEST.fullmatch(pin) or msi.suffix.lower() != ".msi":
        raise ValueError("Windows and independent MSI digest required")
    regular(msi)
    if digest(msi) != pin:
        raise ValueError("WSL MSI digest mismatch")
    system = Path(os.environ["SystemRoot"]) / "System32"
    subprocess.run([str(system / "WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile",
                    "-NonInteractive", "-Command", SIGNATURE], check=True, timeout=120,
                   env={**os.environ, "AEGIS_WSL_MSI": str(msi.resolve())})
    return system


def install(msi, pin, source):
    import ctypes
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise ValueError("Windows administrator approval required")
    system = verify(msi, pin)
    if source is not None and (not source.is_dir() or source.is_symlink()):
        raise ValueError("Use a matching trusted local Windows feature source")
    for feature in ("Microsoft-Windows-Subsystem-Linux", "VirtualMachinePlatform"):
        command = [str(system / "dism.exe"), "/Online", "/Enable-Feature",
                   "/FeatureName:" + feature, "/All", "/NoRestart", "/LimitAccess"]
        if source:
            command.append("/Source:" + str(source.resolve()))
        process = subprocess.run(command, timeout=1800, check=False)
        if process.returncode not in {0, 3010}:
            raise ValueError("Offline Windows feature installation failed")
        if process.returncode == 3010:
            print("Restart Windows, then rerun this command. No automatic restart.")
            return
    # Recheck immediately before invoking the signed MSI; no repair or removal
    # of existing WSL distributions is attempted.
    verify(msi, pin)
    result = subprocess.run([str(system / "msiexec.exe"), "/i", str(msi.resolve()), "/quiet",
                             "/norestart"], check=False, timeout=1800)
    if result.returncode not in {0, 3010}:
        raise ValueError("WSL MSI installation failed")
    print("WSL prerequisites installed; restart if Windows requires it.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("msi", type=Path)
    parser.add_argument("--sha512", required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--approved-install", action="store_true")
    args = parser.parse_args()
    try:
        if args.approved_install:
            install(args.msi, args.sha512, args.source)
        else:
            verify(args.msi, args.sha512)
            print("Verified Microsoft-signed WSL MSI")
    except (OSError, ValueError, subprocess.SubprocessError, KeyError):
        parser.exit(1, "Offline WSL prerequisite operation failed. No network fallback.\n")


if __name__ == "__main__":
    main()
