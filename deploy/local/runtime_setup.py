"""Explicit local Docker prerequisite installation from independently trusted media.

The user obtains vendor installers and dependencies separately; no downloading or
license acceptance is automated. A failed install never changes AegisBridge data.
"""
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from deploy.local.offline_bundle import DIGEST, sha512


def target():
    arch = {"x86_64": "amd64", "AMD64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine())
    system = {"win32": "windows", "darwin": "macos", "linux": "linux"}.get(sys.platform)
    if arch is None or system is None:
        raise ValueError("Unsupported runtime platform.")
    return system + "/" + arch


def read_manifest(folder, digest, expected=None):
    path = folder / "runtime.json"
    if not DIGEST.fullmatch(digest.lower()) or path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("Supply a trusted local runtime manifest digest.")
    raw = path.read_bytes()
    if len(raw) > 65536 or hashlib.sha512(raw).hexdigest() != digest.lower():
        raise ValueError("Runtime manifest SHA-512 mismatch.")
    manifest = json.loads(raw)
    if set(manifest) != {"format", "platform", "files"} or type(manifest["format"]) is not int or manifest["format"] != 1:
        raise ValueError("Invalid runtime manifest.")
    expected = expected or target()
    if manifest["platform"] != expected:
        raise ValueError("Runtime installer architecture or operating system differs.")
    files = manifest["files"]
    if not isinstance(files, dict) or not files or len(files) > 80:
        raise ValueError("Invalid runtime file list.")
    for name, checksum in files.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. +~-]{0,180}", name) or not isinstance(checksum, str) or not DIGEST.fullmatch(checksum):
            raise ValueError("Invalid runtime filename or checksum.")
    if expected.startswith("windows/") and ("Docker Desktop Installer.exe" not in files or set(files) - {"Docker Desktop Installer.exe", "wsl.msi"}):
        raise ValueError("Expected the official Docker Desktop installer.")
    if expected.startswith("macos/") and set(files) != {"Docker.dmg"}:
        raise ValueError("Expected the official Docker Desktop disk image.")
    if expected.startswith("linux/"):
        required = ("docker-ce_", "docker-ce-cli_", "containerd.io_", "docker-compose-plugin_")
        if any(not any(name.startswith(prefix) for name in files) for prefix in required) or any(not name.endswith(".deb") for name in files):
            raise ValueError("Supply Docker Engine, CLI, containerd, Compose and all offline DEB dependencies.")
    return manifest


def stage(folder, destination, manifest):
    for name, checksum in manifest["files"].items():
        source, output = folder / name, destination / name
        if source.is_symlink() or not source.is_file():
            raise ValueError("Missing or linked runtime package.")
        with source.open("rb") as incoming, output.open("xb") as out:
            shutil.copyfileobj(incoming, out, length=1024 * 1024)
        if sha512(output) != checksum:
            raise ValueError("Runtime installer checksum mismatch.")


def run(args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def linux_dependency_plan(directory, files, *, execute=subprocess.run):
    """Read-only target APT simulation: reject every missing local package/version.
    No package download or modification happens in simulation.
    """
    env = dict(os.environ, LC_ALL="C")
    packages = {}
    paths = [str(directory / name) for name in sorted(files)]
    for path in paths:
        result = execute(["/usr/bin/dpkg-deb", "-f", path, "Package", "Version", "Architecture"],
                         capture_output=True, text=True, check=True, timeout=30, env=env)
        fields = dict(line.split(": ", 1) for line in result.stdout.splitlines() if ": " in line)
        name, version, arch = fields["Package"], fields["Version"], fields["Architecture"]
        if arch not in {"all", "amd64"} or name in packages:
            raise ValueError("Incompatible or duplicate offline package.")
        packages[name] = version
    result = execute(["/usr/bin/apt-get", "-s", "--no-download", "--no-remove", "install", *paths],
                     capture_output=True, text=True, check=True, timeout=120, env=env)
    for line in result.stdout.splitlines():
        if line.startswith("Remv "):
            raise ValueError("Offline installation must not remove other packages.")
        if line.startswith("Inst "):
            match = re.match(r"^Inst ([^ ]+) (?:\[[^]]+\] )?\(([^ ]+)", line)
            if not match or packages.get(match[1].split(":")[0]) != match[2]:
                raise ValueError("Offline dependency closure incomplete; acquire all missing package versions.")
    return len(packages)


def install(folder, digest, authorized=False):
    if not authorized:
        raise ValueError("Local runtime installation requires explicit approval.")
    manifest = read_manifest(folder, digest)
    system = manifest["platform"].split("/")[0]
    with tempfile.TemporaryDirectory(prefix="aegis-runtime-") as tmp:
        directory = Path(tmp)
        stage(folder, directory, manifest)
        if system == "windows":
            # Keep the vendor UI and licensing prompt. Do not silently install WSL,
            # enable Windows features, accept terms or suppress elevation prompts.
            if "wsl.msi" in manifest["files"]:
                # Explicit local vendor dialog; never enable OS features, accept
                # terms or invoke an online WSL installation command.
                run(["msiexec.exe", "/i", str(directory / "wsl.msi")])
            executable = directory / "Docker Desktop Installer.exe"
            run([str(executable), "install", "--backend=wsl-2"])
        elif system == "macos":
            mount = directory / "mount"
            mount.mkdir()
            run(["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint",
                 str(mount), str(directory / "Docker.dmg")], capture_output=True)
            try:
                installer = mount / "Docker.app/Contents/MacOS/install"
                if not installer.is_file():
                    raise ValueError("Invalid Docker installer disk image.")
                # AppleScript requests administrator consent; quoted form protects path.
                run(["/usr/bin/osascript", "-e",
                     'on run argv\n do shell script (quoted form of (item 1 of argv)) with administrator privileges\nend run',
                     str(installer)], capture_output=True)
            finally:
                run(["/usr/bin/hdiutil", "detach", str(mount)], capture_output=True)
            run(["/usr/bin/open", "-a", "/Applications/Docker.app"])
        else:
            # DEB installation on supported Debian/Ubuntu systems, without apt fetching.
            os_release = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines()
                              if "=" in line and not line.startswith("#"))
            if os_release.get("ID", "").strip('"') not in ("debian", "ubuntu"):
                raise ValueError("Offline Engine packages currently support Debian and Ubuntu.")
            linux_dependency_plan(directory, manifest["files"])
            paths = [str(directory / name) for name in sorted(manifest["files"])]
            prefix = [] if os.geteuid() == 0 else ["/usr/bin/pkexec"]
            run([*prefix, "/usr/bin/dpkg", "--install", *paths], capture_output=True)
            run([*prefix, "/usr/bin/systemctl", "start", "docker"], capture_output=True)
    # Do not grant docker-group membership (root-equivalent) or start a remote context.
    # The caller probes the local engine after vendor configuration/reboot.

