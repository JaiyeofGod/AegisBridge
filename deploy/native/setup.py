"""AegisBridge offline native preview installer and launcher.

Install and launch are explicit, separate operations; no host feature enablement,
network downloads, Docker runtime, automatic upgrades or uninstallation.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import socket
import signal
import stat
import subprocess
import sys

from deploy.native import linux_install, media, vm_stage, wsl, wsl_prerequisites

LINUX_RUN = r"""
set -eu
root=$1
shift
mount --make-rprivate /
mount -t proc proc "$root/proc"
mount --rbind /dev "$root/dev"
mount --make-rslave "$root/dev"
mount -t tmpfs -o mode=1777 tmpfs "$root/dev/shm"
exec chroot --userspec=10001:10001 "$root" /bin/bash /opt/aegisbridge/deploy/native/guest_launch.sh "$@"
"""


def target(system, machine):
    arch = {"amd64": "amd64", "x86_64": "amd64", "arm64": "arm64", "aarch64": "arm64"}.get(machine.lower())
    os_name = {"Windows": "windows", "Linux": "linux", "Darwin": "macos"}.get(system)
    if not arch or not os_name:
        raise ValueError("Unsupported platform")
    return os_name + "/" + arch


def install(source, pin, destination, approved):
    selected = target(platform.system(), platform.machine())
    location = destination.absolute()
    staging = location.with_name(location.name + ".verified-media")
    if location.exists() or location.is_symlink() or staging.exists():
        raise ValueError("Choose a new installation location")
    if selected.startswith("windows/"):
        return wsl.import_preview(source, pin, staging, location)
    if selected.startswith("linux/"):
        if not approved:
            raise ValueError("Linux import requires explicit dedicated VM approval")
        return linux_install.install(source, pin, staging, location)
    archive = media.stage(source, pin, selected, staging)
    return vm_stage.unpack(archive, location)


def run_mac_guest(arguments):
    """Keep the disk lock until the VM helper finishes its graceful stop."""
    with subprocess.Popen(arguments) as child:
        def forward(signum, _frame):
            if child.poll() is None:
                child.send_signal(signum)
        previous = {sig: signal.signal(sig, forward) for sig in (signal.SIGINT, signal.SIGTERM)}
        try:
            code = child.wait()
            if code:
                raise subprocess.CalledProcessError(code, arguments)
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)


def launch(location, approved, helper, mode="demo", account=False, reader=False, reader_media=None, reader_address=None, show_demo_credentials=False, recover_account=False):
    selected = target(platform.system(), platform.machine())
    if mode not in {"demo", "live"} or (mode == "demo" and (account or reader)):
        raise ValueError("Unsupported native launch mode")
    if recover_account and (not selected.startswith("macos/") or mode != "live" or account or reader or reader_media is not None):
        raise ValueError("Recovery is a separate macOS Live launch")
    if (recover_account or (account and selected.startswith("macos/"))) and not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise ValueError("Local terminal required for private account recovery")
    if show_demo_credentials and (mode != "demo" or not selected.startswith("macos/")
                                  or not sys.stdin.isatty() or not sys.stdout.isatty()):
        raise ValueError("Demo credential display requires macOS Demo and a local terminal")
    if reader and not selected.startswith("linux/"):
        raise ValueError("Use private reader media for Windows/macOS")
    if (reader_media is None) != (reader_address is None):
        raise ValueError("Private reader media and approved address required together")
    if reader_media is not None:
        if mode != "live" or account or reader or selected.startswith("linux/"):
            raise ValueError("Initialize the native Live account before connecting reader media")
        from deploy.native.reader_media import address, open_media
        reader_address = address(reader_address)
        reader_media = reader_media.absolute()
        reader_data = open_media(reader_media)
    else:
        reader_data = None
    if selected.startswith("windows/"):
        executable = Path(os.environ["SystemRoot"]) / "System32/wsl.exe"
        return wsl.launch_live(executable, account, reader_address, reader_data) if mode == "live" else wsl.launch_demo(executable)
    if location is None or location.resolve() != location or not location.is_dir():
        raise ValueError("Canonical installed guest location required")
    if selected.startswith("linux/"):
        if (not approved or os.geteuid() != 0
                or {name for _, name in socket.if_nameindex()} != {"lo"}
                or subprocess.run(["/usr/bin/systemd-detect-virt", "--vm", "--quiet"]).returncode):
            raise ValueError("Launch only in explicitly approved isolated Linux VM")
        # These files are created inside the installed guest by its owner;
        # never pass host credential paths or secret values on the command line.
        args = [mode]
        if account:
            args += ["--account-file", "/home/aegis-native/account.json"]
        if reader:
            args += ["--wazuh-reader", "/home/aegis-native/wazuh-reader.json"]
        subprocess.run(["/usr/bin/unshare", "--mount", "--pid", "--ipc", "--uts", "--fork",
                        "/bin/bash", "-c", LINUX_RUN, "native-launch", str(location), *args],
                       check=True)
        return
    # The signed/ad-hoc signed helper is distributed next to the host executable.
    if not helper.is_file() or helper.is_symlink():
        raise ValueError("Packaged macOS VM helper missing")
    info = location.lstat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Private macOS installation directory required")
    import fcntl
    fd = os.open(location / ".vm.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        lock = os.fstat(fd)
        if not stat.S_ISREG(lock.st_mode) or lock.st_uid != os.getuid() or lock.st_nlink != 1:
            raise ValueError("Invalid VM lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        files = [location / name for name in ("kernel", "initrd", "disk.raw")]
        for path in files:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
                raise ValueError("Invalid installed VM media")
        arguments = [str(helper), *map(str, files), mode]
        if show_demo_credentials:
            arguments.append("show-demo-credentials")
        if account:
            arguments.append("initial-account")
        if recover_account:
            arguments.append("recover-account")
        if reader_media is not None:
            arguments += ["reader", str(reader_media), reader_address]
        if account or recover_account:
            # The host terminal does not inherit guest serial echo settings.
            import termios
            if not sys.stdin.isatty():
                raise ValueError("Interactive Mac setup requires a local terminal")
            original = termios.tcgetattr(sys.stdin.fileno())
            private = termios.tcgetattr(sys.stdin.fileno())
            private[3] &= ~termios.ECHO
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSAFLUSH, private)
            try:
                run_mac_guest(arguments)
            finally:
                termios.tcsetattr(sys.stdin.fileno(), termios.TCSAFLUSH, original)
        else:
            run_mac_guest(arguments)
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("platform")
    setup = sub.add_parser("install")
    setup.add_argument("--media", type=Path, help="Default: media directory next to the packaged executable")
    setup.add_argument("--sha512", required=True)
    setup.add_argument("--location", type=Path, required=True)
    setup.add_argument("--approved-dedicated-vm", action="store_true")
    prerequisites = sub.add_parser("windows-prerequisites")
    prerequisites.add_argument("--msi", type=Path, required=True)
    prerequisites.add_argument("--sha512", required=True)
    prerequisites.add_argument("--source", type=Path)
    prerequisites.add_argument("--approved-install", action="store_true")
    start = sub.add_parser("launch")
    start.add_argument("--location", type=Path)
    start.add_argument("--approved-dedicated-vm", action="store_true")
    start.add_argument("--mode", choices=("demo", "live"), default="demo")
    start.add_argument("--show-demo-credentials", action="store_true",
                       help="macOS Demo only: display the password privately in the local terminal")
    account = start.add_mutually_exclusive_group()
    account.add_argument("--initial-account", action="store_true")
    account.add_argument("--recover-account", action="store_true")
    start.add_argument("--wazuh-reader", action="store_true")
    start.add_argument("--reader-media", type=Path, help="Private, locally provisioned reader envelope; Windows/macOS only")
    start.add_argument("--reader-address", help="Approved private IPv4 indexer address, fixed port 9200")
    acceptance = sub.add_parser("verify-live", help="Read-only fresh native Live telemetry acceptance")
    acceptance.add_argument("--alert-id", required=True)
    acceptance.add_argument("--agent", required=True)
    acceptance.add_argument("--since", required=True, help="ISO8601 timezone-aware test start")
    acceptance.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args()
    try:
        if args.action == "platform":
            print(target(platform.system(), platform.machine()))
        elif args.action == "install":
            source = args.media
            if source is None:
                if not getattr(sys, "frozen", False):
                    raise ValueError("Explicit media path required outside the packaged installer")
                source = Path(sys.executable).parent / "media"
            print(install(source, args.sha512, args.location, args.approved_dedicated_vm))
        elif args.action == "windows-prerequisites":
            if args.approved_install:
                wsl_prerequisites.install(args.msi, args.sha512, args.source)
            else:
                wsl_prerequisites.verify(args.msi, args.sha512)
                print("Verified Microsoft-signed WSL MSI")
        elif args.action == "verify-live":
            from deploy.native.desktop_acceptance import interactive
            interactive(args.alert_id, args.agent, args.since, args.timeout)
        else:
            directory = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
            launch(args.location, args.approved_dedicated_vm, directory / "native-macos-vm",
                   args.mode, args.initial_account, args.wazuh_reader, args.reader_media, args.reader_address,
                   args.show_demo_credentials, args.recover_account)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        parser.exit(1, "Native preview setup failed; existing state was not removed.\n")


if __name__ == "__main__":
    main()
