"""Transfer verified application images between local Docker hosts.

This is an application-image bundle, not a native installer or a Wazuh bundle.
Acquire the manifest SHA-512 through a separately trusted channel.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = "images.tar"
MANIFEST = "manifest.json"
IMAGES = (
    "postgres:18", "valkey/valkey:8", "chrislusf/seaweedfs:4.48",
    "aegisbridge-demo-api:latest", "aegisbridge-demo-worker:latest",
    "aegisbridge-demo-web:latest", "aegisbridge-live-api:latest",
    "aegisbridge-live-worker:latest", "aegisbridge-live-scheduler:latest",
    "aegisbridge-live-web:latest",
)
CONFIGS = ("deploy/local/compose.yaml", "deploy/local/live.yaml", "deploy/local/managed-wazuh.yaml")
MAX_MANIFEST = 65536
DIGEST = re.compile(r"[0-9a-f]{128}")
IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")


def sha512(path):
    with path.open("rb") as file:
        digest = hashlib.sha512()
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def config_hashes():
    return {name: sha512(ROOT / name) for name in CONFIGS}


def local_host(endpoint):
    # No TCP, SSH, remote named pipes or ambiguous context overrides.
    return isinstance(endpoint, str) and (
        endpoint.startswith("unix:///") and len(endpoint) > len("unix:///")
        or re.fullmatch(r"npipe:////\./pipe/(docker_engine|dockerDesktopLinuxEngine)", endpoint)
    )


class LocalDocker:
    def __init__(self, executable="docker"):
        if any(os.environ.get(k) for k in ("DOCKER_HOST", "DOCKER_CONTEXT")):
            raise ValueError("Select a local Docker context first; unset DOCKER_HOST and DOCKER_CONTEXT.")
        self.env = {k: v for k, v in os.environ.items()
                    if k not in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH")}
        if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
            original = self.env.pop("LD_LIBRARY_PATH_ORIG", None)
            if original is None:
                self.env.pop("LD_LIBRARY_PATH", None)
            else:
                self.env["LD_LIBRARY_PATH"] = original
        self.process_options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        raw = subprocess.run(
            [executable, "context", "inspect", "--format", "{{json .Endpoints.docker.Host}}"],
            env=self.env, check=True, text=True, capture_output=True, **self.process_options,
        ).stdout
        self.host = json.loads(raw)
        if not local_host(self.host):
            raise ValueError("A local Docker socket or local Windows Docker named pipe is required.")
        self.command = [executable, "--host", self.host]

    def run(self, *parts):
        return subprocess.run([*self.command, *parts], env=self.env, check=True,
                              text=True, capture_output=True, **self.process_options).stdout

    def platform(self):
        info = json.loads(self.run("info", "--format", "{{json .}}"))
        arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(info["Architecture"], info["Architecture"])
        if info["OSType"] != "linux" or arch not in ("amd64", "arm64"):
            raise ValueError("A supported Linux container engine (amd64 or arm64) is required.")
        return "linux/" + arch

    def images(self):
        rows = {}
        for line in self.run("image", "ls", "--no-trunc", "--format", "{{json .}}").splitlines():
            row = json.loads(line)
            if row["Tag"] != "<none>" and row["Repository"] != "<none>":
                rows[row["Repository"] + ":" + row["Tag"]] = row["ID"]
        return rows

    def verify_images(self, expected, platform):
        for name, identity in expected.items():
            image = json.loads(self.run("image", "inspect", name))[0]
            if image["Id"] != identity or image["Os"] + "/" + image["Architecture"] != platform:
                raise ValueError("Image identity or platform mismatch: " + name)


def export_bundle(destination, docker, *, images=None, configuration=None):
    """Save only explicit image tags, never containers, volumes or configuration."""
    platform = docker.platform()
    existing = docker.images()
    images = IMAGES if images is None else images
    configuration = config_hashes() if configuration is None else configuration
    expected = {name: existing.get(name) for name in images}
    if any(not IMAGE_ID.fullmatch(identity or "") for identity in expected.values()):
        raise ValueError("Required application images are missing. Build both workspaces in a trusted build environment first.")
    docker.verify_images(expected, platform)
    destination.mkdir(mode=0o700)
    try:
        archive = destination / ARCHIVE
        docker.run("image", "save", "--output", str(archive.resolve()), *images)
        docker.verify_images(expected, platform)
        manifest = {"format": 1, "platform": platform, "images": expected,
                    "configuration": configuration,
                    "archive_sha512": sha512(archive), "archive_bytes": archive.stat().st_size}
        (destination / MANIFEST).write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        return sha512(destination / MANIFEST)
    except BaseException:
        shutil.rmtree(destination)
        raise


def read_manifest(bundle, trusted_sha512, *, images=None, configuration=None):
    required_images = IMAGES if images is None else images
    configuration = config_hashes() if configuration is None else configuration
    if not DIGEST.fullmatch(trusted_sha512.lower()):
        raise ValueError("Supply a separately trusted SHA-512 for the manifest.")
    path = bundle / MANIFEST
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_MANIFEST:
        raise ValueError("Missing or invalid manifest.")
    with path.open("rb") as file:
        raw = file.read(MAX_MANIFEST + 1)
    if len(raw) > MAX_MANIFEST or hashlib.sha512(raw).hexdigest() != trusted_sha512.lower():
        raise ValueError("Manifest SHA-512 mismatch.")
    manifest = json.loads(raw)
    if not isinstance(manifest, dict) or set(manifest) != {
        "format", "platform", "images", "configuration", "archive_sha512", "archive_bytes"
    }:
        raise ValueError("Invalid bundle manifest.")
    if type(manifest["format"]) is not int or manifest["format"] != 1:
        raise ValueError("Unsupported bundle format.")
    images = manifest["images"]
    if (not isinstance(images, dict) or set(images) != set(required_images)
            or any(not isinstance(v, str) or not IMAGE_ID.fullmatch(v) for v in images.values())):
        raise ValueError("Incomplete or unexpected application image set.")
    if manifest["platform"] not in ("linux/amd64", "linux/arm64") or manifest["configuration"] != configuration:
        raise ValueError("Bundle platform or deployment configuration is incompatible.")
    if (not isinstance(manifest["archive_sha512"], str) or not DIGEST.fullmatch(manifest["archive_sha512"])
            or type(manifest["archive_bytes"]) is not int or manifest["archive_bytes"] <= 0):
        raise ValueError("Invalid image archive metadata.")
    return manifest


def import_bundle(bundle, trusted_sha512, docker, *, images=None, configuration=None, replace=None):
    """Verify before load, refuse conflicting tags, and recheck exact image identities.

    Copy into private staging before hashing so a removable source cannot swap the
    archive between verification and load. Only an explicit, verified old-ID map
    from the upgrade transaction permits replacing application tags.
    """
    manifest = read_manifest(bundle, trusted_sha512, images=images, configuration=configuration)
    if docker.platform() != manifest["platform"]:
        raise ValueError("Bundle does not match the local Docker engine platform.")
    expected = manifest["images"]
    existing = docker.images()
    conflicts = {name: existing[name] for name, identity in expected.items()
                 if name in existing and existing[name] != identity}
    if conflicts and (replace != conflicts or any(not name.startswith("aegisbridge-") for name in conflicts)):
        raise ValueError("Existing image tags differ; no overwrite or upgrade attempted.")
    if replace and replace != conflicts:
        raise ValueError("Verified upgrade baseline changed before import.")
    source = bundle / ARCHIVE
    if source.is_symlink() or not source.is_file() or source.stat().st_size != manifest["archive_bytes"]:
        raise ValueError("Missing or incomplete image archive.")
    with tempfile.TemporaryDirectory(prefix="aegisbridge-images-") as temp:
        staged = Path(temp) / ARCHIVE
        with source.open("rb") as incoming, staged.open("xb") as outgoing:
            remaining = manifest["archive_bytes"]
            while remaining:
                chunk = incoming.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise ValueError("Incomplete image archive.")
                outgoing.write(chunk)
                remaining -= len(chunk)
            if incoming.read(1):
                raise ValueError("Unexpected image archive size.")
        if sha512(staged) != manifest["archive_sha512"]:
            raise ValueError("Image archive SHA-512 mismatch.")
        docker.run("image", "load", "--input", str(staged))
        docker.verify_images(expected, manifest["platform"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("export", "import"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--manifest-sha512")
    parser.add_argument("--apply", action="store_true", help="Explicitly authorize local image import")
    args = parser.parse_args()
    try:
        if args.action == "import":
            if not args.apply or not args.manifest_sha512:
                parser.error("Import requires --apply and a separately trusted --manifest-sha512.")
            import_bundle(args.directory, args.manifest_sha512, LocalDocker())
            print("Verified local images imported. Use start.py --offline with the matching source.")
        else:
            print("Manifest SHA-512:", export_bundle(args.directory, LocalDocker()))
            print("Transfer this digest through a separately trusted channel. Bundle contains application images only.")
    except (ValueError, OSError, KeyError, TypeError, subprocess.CalledProcessError):
        # Do not print raw Docker errors (may contain private host configuration).
        sys.exit("Offline bundle action failed. Check integrity, platform, local Docker, available disk and existing tags. No volumes were removed.")


if __name__ == "__main__":
    main()

