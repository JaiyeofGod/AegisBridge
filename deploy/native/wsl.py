"""Explicit Windows WSL2 preview import of independently verified native media.

Does not enable Windows features, download WSL, launch a guest or delete any
registered distribution. The root filesystem must be built and reviewed first.
"""
from __future__ import annotations

import argparse
import os
import platform
import subprocess
from pathlib import Path

from deploy.native.media import stage

NAME = "AegisBridge-Native-Preview"


def host_target(machine: str) -> str:
    if machine.lower() in {"amd64", "x86_64"}:
        return "windows/amd64"
    if machine.lower() in {"arm64", "aarch64"}:
        return "windows/arm64"
    raise ValueError("Unsupported Windows processor architecture")


def distro_names(raw: bytes) -> set[str]:
    # WSL commonly emits UTF-16LE even when output is redirected.
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else (
        "utf-16-le" if b"\x00" in raw else "utf-8-sig")
    return {line.strip().casefold() for line in raw.decode(encoding).splitlines() if line.strip()}


def commands(wsl: Path, location: Path, archive: Path) -> tuple[list[str], list[str]]:
    if not all(p.is_absolute() for p in (wsl, location, archive)):
        raise ValueError("Absolute WSL paths are required")
    return ([str(wsl), "--list", "--quiet"],
            [str(wsl), "--import", NAME, str(location), str(archive), "--version", "2"])


def import_preview(media: Path, catalog_sha512: str, staging: Path, location: Path):
    if os.name != "nt":
        raise ValueError("WSL preview import requires Windows")
    target = host_target(platform.machine())
    system_root = Path(os.environ["SystemRoot"])
    wsl = system_root / "System32/wsl.exe"
    if not wsl.is_file() or location.exists() or location.is_symlink():
        raise ValueError("WSL must already be enabled and the install location must be new")
    # No user-selected distribution name, shell, or unregister operation.
    archive = stage(media, catalog_sha512, target, staging)
    if archive.suffix != ".tar":
        raise ValueError("WSL rootfs media must contain a tar artifact")
    list_cmd, import_cmd = commands(wsl, location, archive)
    available = subprocess.run(list_cmd, check=True, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, timeout=30)
    if NAME.casefold() in distro_names(available.stdout):
        raise ValueError("AegisBridge preview distribution already exists")
    if location.exists() or location.is_symlink():
        raise ValueError("Installation location is occupied")
    subprocess.run(import_cmd, check=True, timeout=600)
    result = subprocess.run(list_cmd, check=True, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=30)
    if NAME.casefold() not in distro_names(result.stdout):
        raise ValueError("WSL did not report the imported distribution")
    return NAME


def launch_demo(wsl: Path):
    if os.name != "nt" or not wsl.is_file():
        raise ValueError("Windows WSL required")
    # A fixed distribution, account, script and mode. No arbitrary shell or root.
    subprocess.run([str(wsl), "--distribution", NAME, "--user", "aegis-native",
                    "--exec", "/bin/bash", "/opt/aegisbridge/deploy/native/guest_launch.sh", "demo"],
                   check=True)


def live_command(wsl: Path, initial=False, reader_address=None):
    if not wsl.is_absolute():
        raise ValueError("Absolute WSL executable required")
    base = [str(wsl), "--distribution", NAME, "--user", "root", "--exec",
            "/bin/bash", "/opt/aegisbridge/deploy/native/wsl_live.sh"]
    if reader_address is not None:
        from deploy.native.reader_media import address
        if initial:
            raise ValueError("Initialize the local account before connecting reader media")
        return base + ["reader", address(reader_address)]
    return base + ["initial-account" if initial else "restart"]


def launch_live(wsl: Path, initial=False, reader_address=None, reader_data=None):
    if os.name != "nt" or not wsl.is_file():
        raise ValueError("Windows WSL required")
    if (reader_address is None) != (reader_data is None):
        raise ValueError("Reader address and media required together")
    subprocess.run(live_command(wsl, initial, reader_address), input=reader_data, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--media", type=Path, required=True)
    parser.add_argument("--sha512", required=True)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--location", type=Path, required=True)
    parser.add_argument("--approved-preview", action="store_true", required=True)
    args = parser.parse_args()
    try:
        print("Imported:", import_preview(args.media, args.sha512, args.stage.absolute(),
                                         args.location.absolute()))
    except (OSError, ValueError, subprocess.SubprocessError, KeyError):
        parser.exit(1, "WSL preview import failed. Existing distributions were not removed.\n")


if __name__ == "__main__":
    main()
