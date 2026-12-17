"""Install a pinned official Wazuh agent on an authorized endpoint.

Package downloads and verification stay on that endpoint; no remote execution,
automatic elevation, or enrollment without explicit authorization is performed.
"""
import argparse
import ctypes
import hashlib
import hmac
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import tempfile
from pathlib import Path

from deploy.local.wazuh import VERSION


def package_names(system, machine):
    arch = machine.lower()
    x86 = arch in ("amd64", "x86_64")
    arm = arch in ("arm64", "aarch64")
    if system == "Windows" and x86:
        return [f"wazuh-agent-{VERSION}-1.msi"]
    if system == "Darwin" and (x86 or arm):
        return [f"wazuh-agent-{VERSION}-1.{'intel64' if x86 else 'arm64'}.pkg"]
    if system == "Linux" and (x86 or arm):
        return [
            f"wazuh-agent_{VERSION}-1_{'amd64' if x86 else 'arm64'}.deb",
            f"wazuh-agent-{VERSION}-1.{'x86_64' if x86 else 'aarch64'}.rpm",
        ]
    raise ValueError("Unsupported endpoint OS or architecture.")


VENDOR = "https://packages.wazuh.com/4.x/"
MAX_PACKAGE = 256 * 1024 * 1024


def package_urls(name):
    # Derive only known, pinned native filenames, never an operator-supplied URL.
    allowed = {n for system, machine in (("Linux", "amd64"), ("Linux", "arm64"),
        ("Darwin", "amd64"), ("Darwin", "arm64"), ("Windows", "amd64"))
        for n in package_names(system, machine)}
    if name not in allowed:
        raise ValueError("Unknown pinned agent package.")
    directory = {".deb": "apt/pool/main/w/wazuh-agent/", ".rpm": "yum/",
                 ".pkg": "macos/", ".msi": "windows/"}[Path(name).suffix]
    return VENDOR + directory + name, VENDOR + f"checksums/wazuh/{VERSION}/{name}.sha512"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Unexpected vendor download redirect.")


def vendor_download(url, destination, maximum):
    # System CA trust, no ambient proxies or redirects. No credentials or key
    # material are sent. Bound both bytes and elapsed time.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    deadline = time.monotonic() + 180
    with opener.open(url, timeout=15) as response, destination.open("xb") as target:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("Unexpected vendor download response.")
        declared = response.headers.get("Content-Length")
        if declared is not None and (not declared.isdigit() or not 0 < int(declared) <= maximum):
            raise ValueError("Unexpected vendor download size.")
        size = 0
        while True:
            if time.monotonic() > deadline:
                raise ValueError("Vendor download timed out.")
            block = response.read(min(65536, maximum - size + 1))
            if not block:
                break
            size += len(block)
            if size > maximum:
                raise ValueError("Vendor download exceeds size limit.")
            target.write(block)
        if not size or (declared is not None and size != int(declared)):
            raise ValueError("Incomplete vendor download.")


def checksum_digest(raw, name):
    match = re.fullmatch(r"([a-fA-F0-9]{128})[ \t]+\*?([^\r\n]+)[\r\n]*", raw)
    if not match or match[2] != name:
        raise ValueError("Vendor checksum does not identify the pinned package.")
    return match[1].lower()


def selected_package(system, machine):
    names = package_names(system, machine)
    if len(names) == 1:
        return names[0]
    if shutil.which("dpkg"):
        return names[0]
    if shutil.which("rpm"):
        return names[1]
    raise ValueError("No supported native Linux package manager found.")


def download_package(directory, name):
    package_url, checksum_url = package_urls(name)
    checksum = directory / (name + ".sha512")
    package = directory / name
    vendor_download(checksum_url, checksum, 4096)
    expected = checksum_digest(checksum.read_text(encoding="ascii"), name)
    vendor_download(package_url, package, MAX_PACKAGE)
    verify_package(package, expected, [name])
    return package, expected


def install_downloaded(system, machine, approved):
    if not approved or not elevated(system):
        raise ValueError("Download and installation require explicit administrator approval.")
    if existing_agent(system):
        raise ValueError("Existing Wazuh installation detected. Do not overwrite it.")
    with tempfile.TemporaryDirectory(prefix="aegis-download-") as directory:
        package, expected = download_package(Path(directory), selected_package(system, machine))
        install(package, expected, system, machine, approved)


def verify_package(path, expected, names):
    if path.name not in names or not path.is_file() or path.is_symlink():
        raise ValueError("Select the official pinned package for this endpoint.")
    if not re.fullmatch(r"[a-fA-F0-9]{128}", expected or ""):
        raise ValueError("Supply the SHA-512 published by the trusted vendor.")
    digest = hashlib.sha512()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(block)
    if not hmac.compare_digest(digest.hexdigest(), expected.lower()):
        raise ValueError("Package checksum does not match.")


def existing_agent(system):
    if system == "Darwin":
        return Path("/Library/Ossec").exists()
    if system == "Linux":
        return Path("/var/ossec").exists()
    return any((Path(os.environ.get(key, default)) / "ossec-agent").exists()
               for key, default in (("ProgramFiles", r"C:\Program Files"),
                                    ("ProgramFiles(x86)", r"C:\Program Files (x86)")))


def elevated(system):
    if system == "Windows":
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    return os.geteuid() == 0


def install_command(system, path):
    if system == "Darwin":
        return ["installer", "-pkg", str(path), "-target", "/"]
    if system == "Windows":
        # No quiet switch; the user can review the vendor installer.
        return ["msiexec.exe", "/i", str(path)]
    if path.suffix == ".deb":
        return ["dpkg", "-i", str(path)]
    if path.suffix == ".rpm":
        return ["rpm", "-i", str(path)]
    raise ValueError("Unsupported package format.")


def install(path, expected, system, machine, approved):
    if not approved:
        raise ValueError("Use --apply only on an endpoint you own or are authorized to administer.")
    if not elevated(system):
        raise ValueError("Run from an administrator terminal; no automatic elevation.")
    if existing_agent(system):
        raise ValueError("Existing Wazuh installation detected. Do not overwrite it.")
    names = package_names(system, machine)
    # Copy to a private temporary directory and verify the exact bytes installed.
    if path.is_symlink() or path.name not in names or not path.is_file():
        raise ValueError("Select the official pinned package for this endpoint.")
    with tempfile.TemporaryDirectory(prefix="aegis-agent-") as tmp:
        staged = Path(tmp) / path.name
        shutil.copyfile(path, staged)
        verify_package(staged, expected, names)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("WAZUH_", "OSSEC_"))}
        if system == "Darwin":
            # Do not let a preexisting vendor installer configuration enroll the endpoint.
            if Path("/tmp/wazuh_envs").exists() or Path("/tmp/wazuh_envs").is_symlink():
                raise ValueError("Existing Wazuh installer settings found; inspect them first.")
            signature = subprocess.run(["pkgutil", "--check-signature", str(staged)],
                                       check=True, text=True, capture_output=True)
            if ("Wazuh" not in signature.stdout or
                    "signed by a certificate trusted by" not in signature.stdout.lower()):
                raise ValueError("Package signer could not be verified.")
        elif system == "Windows":
            env["AEGIS_AGENT_PACKAGE"] = str(staged)
            subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                            "$s=Get-AuthenticodeSignature -LiteralPath $env:AEGIS_AGENT_PACKAGE;"
                            "if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'Wazuh') { exit 1 }"],
                           env=env, check=True, capture_output=True)
        elif staged.suffix == ".rpm":
            subprocess.run(["rpm", "--checksig", str(staged)], check=True, capture_output=True)
        subprocess.run(install_command(system, staged), check=True, env=env)
    print("Vendor installer completed. Agent has not been enrolled by AegisBridge.")


def read_local_key(path):
    """Read only a bounded, private regular file, never from command arguments."""
    from deploy.local.enrollment import decode_key
    import stat

    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "r", encoding="ascii") as source:
        info = os.fstat(source.fileno())
        allowed = {os.geteuid()}
        if os.environ.get("SUDO_UID", "").isdigit():
            allowed.add(int(os.environ["SUDO_UID"]))
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077
                or info.st_uid not in allowed or info.st_size > 1025):
            raise ValueError("Select a private enrollment key file owned by you.")
        try:
            token = source.read(1026).strip()
        except UnicodeError:
            raise ValueError("Invalid enrollment key format.") from None
    return token, decode_key(token)


def local_agent_config(original, manager="127.0.0.1"):
    """Accept the pinned package\x27s single intended TCP server only."""
    from deploy.local.lab_network import private_ip
    if manager != "127.0.0.1":
        manager = str(private_ip(manager))
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring("<aegis>" + original + "</aegis>")
    except ET.ParseError:
        raise ValueError("Cannot validate the agent configuration; inspect it manually.") from None
    clients = root.findall("./ossec_config/client")
    if len(clients) != 1 or len(clients[0].findall("server")) != 1:
        raise ValueError("Expected a single local agent server; existing configuration retained.")
    server = clients[0].find("server")
    if (server.findtext("port") != "1514" or server.findtext("protocol") != "tcp"
            or len(server.findall("address")) != 1):
        raise ValueError("Expected TCP port 1514; existing configuration retained.")
    address = server.findtext("address")
    if address == manager:
        return original
    if address != "MANAGER_IP" or original.count("<address>MANAGER_IP</address>") != 1:
        raise ValueError("Existing manager address differs; refusing to replace it.")
    return original.replace("<address>MANAGER_IP</address>", f"<address>{manager}</address>")


def require_pinned_linux_agent():
    for executable, args in (
        ("dpkg-query", ["-W", "-f=${Version}", "wazuh-agent"]),
        ("rpm", ["-q", "--qf", "%{VERSION}-%{RELEASE}", "wazuh-agent"]),
    ):
        if shutil.which(executable):
            result = subprocess.run([executable, *args], text=True, capture_output=True, timeout=15)
            if result.returncode == 0 and result.stdout.strip() == VERSION + "-1":
                return
    raise ValueError("Install the verified pinned Wazuh agent package first.")


def verify_macos_endpoint(manager, source):
    """Require a directly attached private adapter with no default route."""
    import ipaddress
    from deploy.local.lab_network import PRIVATE, private_ip

    def output(*args):
        return subprocess.run(args, check=True, text=True, capture_output=True, timeout=15).stdout

    local, peer = private_ip(source), private_ip(manager)
    route = output("/sbin/route", "-n", "get", str(peer))
    devs = re.findall(r"^\s*interface:\s*(\w+)\s*$", route, re.M)
    flags = re.search(r"^\s*flags:\s*<([^>]+)>", route, re.M)
    if len(devs) != 1 or not flags or "GATEWAY" in flags[1].split(",") or not devs[0].startswith("en"):
        raise ValueError("Manager must use a directly attached isolated macOS adapter.")
    dev = devs[0]
    config = output("/sbin/ifconfig", dev)
    if not re.search(r"flags=\d+<[^>]*\bUP\b", config):
        raise ValueError("Lab adapter is not up.")
    addresses = re.findall(r"^\s*inet (\d+\.\d+\.\d+\.\d+) netmask (0x[0-9a-fA-F]+)", config, re.M)
    networks = [ipaddress.IPv4Interface(f"{addr}/{ipaddress.IPv4Address(int(mask, 16))}")
                for addr, mask in addresses if addr == str(local)]
    if len(networks) != 1:
        raise ValueError("The key's assigned IPv4 is not on the manager-facing adapter.")
    network = networks[0].network
    if (not any(network.subnet_of(block) for block in PRIVATE) or network.prefixlen > 30
            or peer not in network or peer in (local, network.network_address, network.broadcast_address)
            or local in (network.network_address, network.broadcast_address)):
        raise ValueError("Manager and endpoint must be distinct hosts on the isolated private subnet.")
    for family in ("inet", "inet6"):
        routes = output("/usr/sbin/netstat", "-rn", "-f", family)
        if any(line.split() and line.split()[0] == "default" and dev in line.split()
               for line in routes.splitlines()):
            raise ValueError("The lab adapter must not carry a default route.")


def endpoint_key(path, system, manager):
    token, fields = read_local_key(path)
    from deploy.local.lab_network import key_ip, verify_endpoint
    source = key_ip(fields[2])
    if manager == "127.0.0.1":
        if source != "any":
            raise ValueError("This key belongs to a remote endpoint; specify the isolated manager IPv4.")
    else:
        if source == "any":
            raise ValueError("A remote endpoint requires an IP-restricted key.")
        (verify_macos_endpoint if system == "Darwin" else verify_endpoint)(manager, source)
    return token, fields


def require_inactive_macos_agent(root):
    control = str(root / "bin/wazuh-control")
    info = subprocess.run([control, "info"], check=True, text=True, capture_output=True, timeout=15).stdout
    if f'WAZUH_VERSION="v{VERSION}"' not in info.splitlines() or 'WAZUH_TYPE="agent"' not in info.splitlines():
        raise ValueError("Install the verified pinned Wazuh agent package first.")
    status = subprocess.run([control, "status"], text=True, capture_output=True, timeout=15).stdout
    if "wazuh-agentd not running" not in status or any(" is running" in line for line in status.splitlines()):
        raise ValueError("The agent must be inactive; existing service retained.")
    loaded = subprocess.run(["/bin/launchctl", "print", "system/com.wazuh.agent"], text=True,
                            capture_output=True, timeout=15)
    if loaded.returncode == 0:
        raise ValueError("The Wazuh launch daemon is already loaded; inspect it before enrollment.")


def enroll_linux(path, system, approved, root=Path("/var/ossec"), *, manager="127.0.0.1"):
    if system != "Linux":
        raise ValueError("Use the matching native endpoint enrollment command.")
    enroll_posix(path, system, approved, root, manager=manager)


def enroll_posix(path, system, approved, root, *, manager="127.0.0.1"):

    if system not in ("Linux", "Darwin"):
        raise ValueError("Use the native Windows PowerShell installer on Windows.")
    if not approved or not elevated(system):
        raise ValueError("Use --apply in an administrator terminal on your authorized endpoint.")
    if system == "Darwin":
        require_inactive_macos_agent(root)
    else:
        require_pinned_linux_agent()
        state = subprocess.run(["systemctl", "is-active", "wazuh-agent"], text=True,
                               capture_output=True, timeout=15)
        if state.returncode != 3 or state.stdout.strip() != "inactive":
            raise ValueError("The agent must be installed and inactive; existing service retained.")
    keys, config = root / "etc/client.keys", root / "etc/ossec.conf"
    if (keys.is_symlink() or config.is_symlink() or not keys.is_file() or not config.is_file()
            or keys.stat().st_size > 0):
        raise ValueError("Existing agent identity or unexpected configuration; refusing to overwrite.")
    token, fields = endpoint_key(path, system, manager)
    original = config.read_text()
    updated = local_agent_config(original, manager)
    backup = config.with_name("ossec.conf.aegis-enrollment.bak")
    if updated != original:
        # Save and stage configuration before importing the key. Preserve the
        # vendor file's owner and mode; never overwrite a previous backup.
        with backup.open("x") as out:
            os.fchmod(out.fileno(), 0o600)
            out.write(original)
            out.flush()
            os.fsync(out.fileno())
    try:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("OSSEC_", "WAZUH_"))}
        # Interactive import over stdin keeps the reusable key out of argv and logs.
        subprocess.run([str(root / "bin/manage_agents")], input="I\n" + token + "\ny\n\nQ\n",
                       check=True, text=True, capture_output=True, env=env, timeout=30)
        if keys.read_text().split() != list(fields):
            raise ValueError("Vendor key import was not confirmed. Inspect the local agent before retrying.")
        if updated != original:
            info = config.stat()
            fd, temp = tempfile.mkstemp(dir=config.parent, prefix=".aegis-agent-")
            try:
                with os.fdopen(fd, "w") as out:
                    os.fchown(out.fileno(), info.st_uid, info.st_gid)
                    os.fchmod(out.fileno(), info.st_mode & 0o777)
                    out.write(updated)
                    out.flush()
                    os.fsync(out.fileno())
                if config.read_text() != original:
                    raise ValueError("Agent configuration changed; inspect before starting.")
                os.replace(temp, config)
            finally:
                Path(temp).unlink(missing_ok=True)
        command = (["/bin/launchctl", "bootstrap", "system", "/Library/LaunchDaemons/com.wazuh.agent.plist"]
                   if system == "Darwin" else ["systemctl", "enable", "--now", "wazuh-agent"])
        subprocess.run(command, check=True, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Enrollment did not complete. Inspect the local agent; identity and backup were retained.") from None
    print("Agent key imported and service started. Verify Active status on the managed server.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["plan", "install", "enroll", "setup"])
    parser.add_argument("--package", type=Path)
    parser.add_argument("--download", action="store_true", help="Download and verify the official pinned package on this endpoint.")
    parser.add_argument("--sha512")
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--manager-ip", default="127.0.0.1")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    system, machine = platform.system(), platform.machine()
    try:
        if args.download and (args.action not in ("setup", "install") or args.package or args.sha512):
            raise ValueError("--download replaces --package and --sha512 for setup or install.")
        if args.action == "plan":
            for name in package_names(system, machine):
                print(name)
            print("Obtain the pinned package and SHA-512 from the official Wazuh distribution.")
        elif args.action in ("enroll", "setup"):
            if not args.key_file:
                raise ValueError("Supply --key-file pointing to the private local enrollment file.")
            if system not in ("Linux", "Darwin"):
                raise ValueError("Use deploy/local/windows-agent.ps1 on Windows.")
            if args.action == "setup":
                if not args.apply or not elevated(system) or not (args.package or args.download):
                    raise ValueError("Setup requires administrator approval and a verified package.")
                endpoint_key(args.key_file, system, args.manager_ip)
                if args.download:
                    install_downloaded(system, machine, args.apply)
                else:
                    install(args.package, args.sha512, system, machine, args.apply)
            root = Path("/Library/Ossec" if system == "Darwin" else "/var/ossec")
            enroll_posix(args.key_file, system, args.apply, root, manager=args.manager_ip)
        elif args.download:
            if system == "Windows":
                raise ValueError("Use deploy/local/windows-agent.ps1 on Windows.")
            install_downloaded(system, machine, args.apply)
        else:
            if not args.package:
                raise ValueError("Supply --package and --sha512.")
            install(args.package, args.sha512, system, machine, args.apply)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        # Do not print subprocess arguments or installer output in the error.
        sys.exit(str(error) if isinstance(error, ValueError) else
                 "Agent installation did not complete. Inspect the local vendor installer.")


if __name__ == "__main__":
    main()
