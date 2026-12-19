"""Seal and inspect versioned, platform-specific offline installation media.

The release preparer supplies already acquired, authorized vendor packages and
verified image bundles. A trusted release.json SHA-512 is conveyed separately.
No fetching, execution, live data export or license acceptance occurs here.
"""
import argparse
import hashlib
import json
import re
import shutil
from pathlib import Path

from deploy.local import offline_bundle as bundle, runtime_setup

INDEX = "release.json"
TARGETS = {
    "windows/amd64": "AegisBridgeSetup-windows.exe",
    "macos/amd64": "AegisBridgeSetup-macos.dmg",
    "macos/arm64": "AegisBridgeSetup-macos.dmg",
    "linux/amd64": "AegisBridgeSetup-linux-amd64.deb",
}
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-[A-Za-z0-9.-]{1,40})?")
REVISION = re.compile(r"[0-9a-f]{40}")


def regular(root, *parts, directory=False):
    path = Path(root)
    for part in ("", *parts):
        if part:
            path /= part
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError("Linked release media is not allowed.")
    if not (path.is_dir() if directory else path.is_file()):
        raise ValueError("Release media component is missing.")
    return path


def read_index(folder, digest, expected=None):
    """Verify catalog and child manifests, not execute/install any payload."""
    folder = Path(folder)
    path = regular(folder, INDEX)
    if not isinstance(digest, str) or not bundle.DIGEST.fullmatch(digest.lower()):
        raise ValueError("Enter the independently trusted release manifest SHA-512.")
    with path.open("rb") as stream:
        raw = stream.read(bundle.MAX_MANIFEST + 1)
    if len(raw) > bundle.MAX_MANIFEST or hashlib.sha512(raw).hexdigest() != digest.lower():
        raise ValueError("Release manifest SHA-512 mismatch.")
    data = json.loads(raw)
    if (not isinstance(data, dict) or set(data) != {"format", "version", "revision", "target", "components"}
            or type(data["format"]) is not int or data["format"] != 1
            or not isinstance(data["version"], str) or not VERSION.fullmatch(data["version"])
            or not isinstance(data["revision"], str) or not REVISION.fullmatch(data["revision"])
            or data["target"] not in TARGETS or data["target"] != (expected or runtime_setup.target())):
        raise ValueError("Unsupported release version, format or target.")
    components = data["components"]
    required = {"application", "runtime", "installer"} | ({"wazuh"} if data["target"].startswith("linux/") else set())
    if (not isinstance(components, dict) or set(components) != required
            or any(not isinstance(v, str) or not bundle.DIGEST.fullmatch(v) for v in components.values())):
        raise ValueError("Incomplete or invalid release component list.")
    validate_components(folder, data)
    return data


def validate_components(folder, data, verify_bytes=False):
    target, components = data["target"], data["components"]
    platform = "linux/" + target.split("/")[1]
    app = regular(folder, "application", directory=True)
    regular(app, bundle.MANIFEST)
    manifest = bundle.read_manifest(app, components["application"])
    if manifest["platform"] != platform:
        raise ValueError("Application image architecture differs from release target.")
    check_archive(app, manifest, verify_bytes)
    runtime = regular(folder, "runtime", directory=True)
    regular(runtime, "runtime.json")
    rt = runtime_setup.read_manifest(runtime, components["runtime"], expected=target)
    for name, digest in rt["files"].items():
        path = regular(runtime, name)
        if verify_bytes and bundle.sha512(path) != digest:
            raise ValueError("Runtime package SHA-512 mismatch.")
    installer = regular(folder, "installer", TARGETS[target])
    if verify_bytes and bundle.sha512(installer) != components["installer"]:
        raise ValueError("Native installer SHA-512 mismatch.")
    if "wazuh" in components:
        from deploy.local import offline_wazuh
        media = regular(folder, "wazuh", directory=True)
        regular(media, bundle.MANIFEST)
        source = offline_wazuh.load_source(media)
        m = bundle.read_manifest(media, components["wazuh"], images=offline_wazuh.IMAGES,
                                 configuration=offline_wazuh.hashes(source))
        if m["platform"] != platform:
            raise ValueError("Wazuh image architecture differs from release target.")
        check_archive(media, m, verify_bytes)


def check_archive(folder, manifest, verify_bytes):
    archive = regular(folder, bundle.ARCHIVE)
    if archive.stat().st_size != manifest["archive_bytes"]:
        raise ValueError("Image archive is incomplete.")
    if verify_bytes and bundle.sha512(archive) != manifest["archive_sha512"]:
        raise ValueError("Image archive SHA-512 mismatch.")


def seal(folder, version, revision, target):
    """Prepare release catalog only from a complete, pre-staged local directory."""
    if target not in TARGETS or not VERSION.fullmatch(version) or not REVISION.fullmatch(revision):
        raise ValueError("Invalid version, source revision or target.")
    folder = Path(folder)
    manifest = folder / INDEX
    if manifest.exists() or manifest.is_symlink():
        raise ValueError("Release manifest already exists; use a new versioned directory.")
    components = {
        "application": bundle.sha512(regular(folder, "application", bundle.MANIFEST)),
        "runtime": bundle.sha512(regular(folder, "runtime", "runtime.json")),
        "installer": bundle.sha512(regular(folder, "installer", TARGETS[target])),
    }
    if target.startswith("linux/"):
        components["wazuh"] = bundle.sha512(regular(folder, "wazuh", bundle.MANIFEST))
    data = dict(format=1, version=version, revision=revision, target=target, components=components)
    validate_components(folder, data, verify_bytes=True)
    raw = (json.dumps(data, sort_keys=True, indent=2) + "\n").encode()
    with manifest.open("xb") as out:
        out.write(raw)
    return hashlib.sha512(raw).hexdigest()


def assemble(destination, version, revision, target, application, runtime, installer, digests, wazuh=None):
    """Copy only allowlisted release files to a new directory and verify staged bytes.

    Inputs must be independently authenticated by the release preparer. Nothing
    under an installed workspace, such as accounts or Wazuh keys, is copied.
    """
    if target not in TARGETS or not VERSION.fullmatch(version) or not REVISION.fullmatch(revision):
        raise ValueError("Invalid version, source revision or target.")
    required = {"application", "runtime", "installer"} | ({"wazuh"} if target.startswith("linux/") else set())
    if (set(digests) != required or any(not isinstance(v, str) or not bundle.DIGEST.fullmatch(v) for v in digests.values())
            or ("wazuh" in required) != (wazuh is not None)):
        raise ValueError("Supply independent digests for all required components.")
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise ValueError("Choose a new release destination.")
    application, runtime, installer = Path(application), Path(runtime), Path(installer)
    bundle.read_manifest(application, digests["application"])
    rt = runtime_setup.read_manifest(runtime, digests["runtime"], expected=target)
    if installer.name != TARGETS[target] or bundle.sha512(regular(installer.parent, installer.name)) != digests["installer"]:
        raise ValueError("Native installer does not match the target or trusted digest.")
    files = [(regular(application, name), Path("application") / name) for name in (bundle.MANIFEST, bundle.ARCHIVE)]
    files += [(regular(runtime, name), Path("runtime") / name) for name in ("runtime.json", *rt["files"])]
    files.append((installer, Path("installer") / installer.name))
    if wazuh is not None:
        from deploy.local import offline_wazuh
        wazuh = Path(wazuh)
        source = offline_wazuh.load_source(wazuh)
        bundle.read_manifest(wazuh, digests["wazuh"], images=offline_wazuh.IMAGES,
                             configuration=offline_wazuh.hashes(source))
        files += [(regular(wazuh, name), Path("wazuh") / name) for name in (bundle.MANIFEST, bundle.ARCHIVE)]
        for name in offline_wazuh.FILES:
            relative = Path("wazuh-source") / name
            files.append((regular(wazuh, *relative.parts), Path("wazuh") / relative))
    destination.mkdir(mode=0o700)
    try:
        for source, relative in files:
            output = destination / relative
            output.parent.mkdir(parents=True, exist_ok=True)
            with source.open("rb") as incoming, output.open("xb") as out:
                shutil.copyfileobj(incoming, out, length=1024 * 1024)
        data = dict(format=1, version=version, revision=revision, target=target, components=digests)
        # Check the staged child manifests and every payload before sealing.
        validate_components(destination, data, verify_bytes=True)
        raw = (json.dumps(data, sort_keys=True, indent=2) + "\n").encode()
        with (destination / INDEX).open("xb") as out:
            out.write(raw)
        return hashlib.sha512(raw).hexdigest()
    except BaseException:
        shutil.rmtree(destination)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    create = sub.add_parser("seal")
    create.add_argument("directory", type=Path)
    create.add_argument("--version", required=True)
    create.add_argument("--revision", required=True)
    create.add_argument("--target", required=True, choices=TARGETS)
    build = sub.add_parser("assemble")
    build.add_argument("directory", type=Path)
    build.add_argument("--version", required=True)
    build.add_argument("--revision", required=True)
    build.add_argument("--target", required=True, choices=TARGETS)
    for name in ("application", "runtime", "installer", "wazuh"):
        build.add_argument("--" + name, type=Path, required=name != "wazuh")
        build.add_argument("--" + name + "-sha512", required=name != "wazuh")
    verify = sub.add_parser("verify")
    verify.add_argument("directory", type=Path)
    verify.add_argument("--sha512", required=True)
    verify.add_argument("--target", choices=TARGETS)
    args = parser.parse_args()
    try:
        if args.action == "seal":
            print("Trusted release manifest SHA-512:", seal(args.directory, args.version, args.revision, args.target))
        elif args.action == "assemble":
            digests = {name: getattr(args, name + "_sha512") for name in ("application", "runtime", "installer", "wazuh")
                       if getattr(args, name + "_sha512") is not None}
            print("Trusted release manifest SHA-512:", assemble(args.directory, args.version, args.revision, args.target,
                  args.application, args.runtime, args.installer, digests, args.wazuh))
        else:
            data = read_index(args.directory, args.sha512, args.target)
            validate_components(args.directory, data, verify_bytes=True)
            print("Verified release:", data["version"], data["target"], data["revision"])
    except (ValueError, OSError, KeyError, TypeError):
        parser.exit(1, "Release media verification failed. Check target, manifest, files and independent digest.\n")


if __name__ == "__main__":
    main()
