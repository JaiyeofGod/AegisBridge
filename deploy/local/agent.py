"""Install a pinned official Wazuh agent on an authorized endpoint.

Package downloads and verification stay on that endpoint; no remote execution,
automatic elevation, or automatic enrollment is performed.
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["plan", "install"])
    parser.add_argument("--package", type=Path)
    parser.add_argument("--sha512")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    system, machine = platform.system(), platform.machine()
    try:
        if args.action == "plan":
            for name in package_names(system, machine):
                print(name)
            print("Obtain the pinned package and SHA-512 from the official Wazuh distribution.")
        else:
            if not args.package:
                raise ValueError("Supply --package and --sha512.")
            install(args.package, args.sha512, system, machine, args.apply)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        # Do not print subprocess arguments or installer output in the error.
        sys.exit(str(error) if isinstance(error, ValueError) else
                 "Agent installation did not complete. Inspect the local vendor installer.")


if __name__ == "__main__":
    main()
