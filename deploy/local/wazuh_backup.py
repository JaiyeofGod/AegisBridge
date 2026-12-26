"""Cold, private, same-revision managed Wazuh backup and fresh-target restore.

Never uploads data, pulls images, overwrites existing volumes, or starts services.
The caller must stop both Live and Wazuh and keep them stopped during backup.
The backup contains sensitive local keys/telemetry; use encrypted local storage.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

from deploy.local import offline_bundle as bundle, offline_wazuh as offline, wazuh
from deploy.local.enrollment import lifecycle_lock, lifecycle_records

MANIFEST = "wazuh-backup.json"
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,100}")
SERVICES = {"wazuh.manager", "wazuh.indexer", "wazuh.dashboard"}
REQUIRED_IMAGES = set(offline.IMAGES[:3])


def expected_images(revision):
    images = offline.release_images(revision)
    return set(images[:3]), set(images)


def project_containers(docker, project, *, all=False):
    return docker.run("ps", *( ["-a"] if all else []), "--filter", "label=com.docker.compose.project=" + project,
                      "--format", "{{.ID}}").splitlines()


def stopped(docker):
    if any(project_containers(docker, project) for project in (wazuh.PROJECT, "aegisbridge-live")):
        raise ValueError("Stop both Live and managed Wazuh before backup or restore.")


def config_volumes(docker, home):
    version = wazuh.STACK_RELEASES[wazuh.stack_revision(home)]
    config = json.loads(offline.command(docker, home, "config", "--format", "json"))
    if set(config["services"]) != SERVICES:
        raise ValueError("Unexpected managed service configuration.")
    for name, service in config["services"].items():
        if service.get("image") != "wazuh/" + name.replace(".", "-") + ":" + version:
            raise ValueError("Unexpected managed image.")
        for mount in service.get("volumes", []):
            if mount.get("type") == "bind" and not Path(mount["source"]).resolve().is_relative_to(home.resolve()):
                raise ValueError("Managed bind mount escapes its private configuration directory.")
            if mount.get("type") not in {"bind", "volume"}:
                raise ValueError("Unsupported managed mount.")
    values = config["volumes"]
    if not values or len(values) > 40:
        raise ValueError("Unexpected managed volume count.")
    result = {}
    for key, value in values.items():
        if not KEY.fullmatch(key) or value.get("name") != wazuh.PROJECT + "_" + key or value.get("external") or value.get("driver_opts") or value.get("driver", "local") != "local":
            raise ValueError("Unexpected managed volume mapping.")
        result[key] = value["name"]
    return result


def volume_names(docker):
    return set(docker.run("volume", "ls", "--format", "{{.Name}}").splitlines())


def inspect_volume(docker, key, name):
    value = json.loads(docker.run("volume", "inspect", name))[0]
    labels = value.get("Labels") or {}
    if (value.get("Name") != name or value.get("Driver") != "local" or value.get("Options")
            or labels.get("com.docker.compose.project") != wazuh.PROJECT or labels.get("com.docker.compose.volume") != key):
        raise ValueError("Unexpected managed volume; refusing to copy.")


def images_for(docker, home):
    required, complete = expected_images(wazuh.stack_revision(home))
    available = docker.images()
    if (home / "offline-images.json").is_file():
        images = json.loads((home / "offline-images.json").read_text())["images"]
    else:
        images = {name: available[name] for name in required}
    if set(images) not in (required, complete) or any(not bundle.IMAGE_ID.fullmatch(v) for v in images.values()):
        raise ValueError("Unexpected managed image identities.")
    docker.verify_images(images, docker.platform())
    # When stopped containers exist, check the exact image used rather than a moved tag.
    for container in project_containers(docker, wazuh.PROJECT, all=True):
        info = json.loads(docker.run("inspect", container))[0]
        if images.get(info["Config"]["Image"]) != info["Image"]:
            raise ValueError("Managed container image differs from selected backup image.")
    return images


def mount(kind, name, readonly=False):
    name = str(name)
    if any(c in name for c in ",\n\r"):
        raise ValueError("Unsupported path in backup mount.")
    return f"type={kind},src={name},dst=/data" + (",readonly" if readonly else "")


def tar_command(docker, image, source, archive, *, restore=False, kind="volume"):
    args = [*docker.command, "run", "--rm", "--pull", "never", "--network", "none", "--read-only", "--user", "0:0"]
    if restore:
        args.append("-i")
    args += ["--mount", mount(kind, source, not restore), "--entrypoint", "tar", image, "--numeric-owner", "-C", "/data"]
    if restore:
        with archive.open("rb") as stream:
            subprocess.run([*args, "-xpf", "-"], stdin=stream, capture_output=True, check=True, env=docker.env, **docker.process_options)
    else:
        fd = os.open(archive, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as stream:
            subprocess.run([*args, "-cf", "-", "."], stdout=stream, stderr=subprocess.PIPE, check=True, env=docker.env, **docker.process_options)
            stream.flush()
            os.fsync(stream.fileno())


def safe_archive(path, *, config=False):
    """Only confined regular objects and internal relative links; no special files."""
    seen = {}
    with tarfile.open(path, "r:") as archive:
        for member in archive:
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts or len(name.parts) > 64 or name in seen:
                raise ValueError("Unsafe or duplicate backup archive member.")
            if any(seen.get(parent) in {"link", "file"} for parent in name.parents):
                raise ValueError("Backup archive descends through a non-directory.")
            if member.isdir():
                seen[name] = "dir"
            elif member.isfile():
                seen[name] = "file"
            elif not config and (member.issym() or member.islnk()):
                target = PurePosixPath(member.linkname)
                if target.is_absolute() or ".." in target.parts or not target.parts:
                    raise ValueError("Unsafe backup link.")
                if member.islnk() and seen.get(target) != "file":
                    raise ValueError("Unrecognized backup hard link.")
                if any(name in prior.parents for prior in seen):
                    raise ValueError("Backup link replaces a directory.")
                seen[name] = "link"
            else:
                raise ValueError("Unsupported backup archive object.")
    if not seen:
        raise ValueError("Empty backup archive.")
    if config and not all(seen.get(PurePosixPath(name)) == "file" for name in ("revision", "credentials.json", "docker-compose.yml")):
        raise ValueError("Missing managed configuration in backup.")


def private_write(path, raw):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def backup(destination, docker, home=None):
    home = wazuh.validated_home() if home is None else Path(home)
    destination = Path(destination).resolve()
    if destination.is_relative_to(home.resolve()) or home.resolve().is_relative_to(destination):
        raise ValueError("Choose a separate private backup directory.")
    wazuh.private_directory(destination.parent)
    revision = wazuh.stack_revision(home)
    version = wazuh.STACK_RELEASES[revision]
    with lifecycle_lock(home):
        stopped(docker)
        volumes = config_volumes(docker, home)
        images = images_for(docker, home)
        for key, name in volumes.items():
            inspect_volume(docker, key, name)
        destination.mkdir(mode=0o700)
        image = images[f"wazuh/wazuh-manager:{version}"]
        tar_command(docker, image, home, destination / "stack.tar", kind="bind")
        safe_archive(destination / "stack.tar", config=True)
        for key, name in volumes.items():
            stopped(docker)
            target = destination / (key + ".tar")
            tar_command(docker, image, name, target)
            safe_archive(target)
        # Preserve revocation tombstones; reusable endpoint export files are excluded.
        records = lifecycle_records(home)
        private_write(destination / "retired.json", json.dumps(records, sort_keys=True).encode())
        stopped(docker)
        data = dict(format=1, revision=revision, platform=docker.platform(), images=images,
                    volumes=volumes, files={f.name: bundle.sha512(f) for f in destination.iterdir()})
        private_write(destination / MANIFEST, (json.dumps(data, sort_keys=True) + "\n").encode())
        return bundle.sha512(destination / MANIFEST)


def verify(folder, digest):
    folder = Path(folder)
    catalog = folder / MANIFEST
    if catalog.is_symlink() or not catalog.is_file() or catalog.stat().st_size > bundle.MAX_MANIFEST or not bundle.DIGEST.fullmatch(digest or ""):
        raise ValueError("Supply the trusted private backup catalog digest.")
    raw = catalog.read_bytes()
    if hashlib.sha512(raw).hexdigest() != digest:
        raise ValueError("Backup catalog digest mismatch.")
    data = json.loads(raw)
    if (set(data) != {"format", "revision", "platform", "images", "volumes", "files"} or type(data["format"]) is not int
            or data["format"] != 1 or data["revision"] not in wazuh.STACK_RELEASES or data["platform"] not in {"linux/amd64", "linux/arm64"}):
        raise ValueError("Unsupported backup catalog.")
    images, volumes, files = data["images"], data["volumes"], data["files"]
    required, complete = expected_images(data["revision"])
    if (set(images) not in (required, complete) or any(not bundle.IMAGE_ID.fullmatch(v) for v in images.values())
            or not 1 <= len(volumes) <= 40 or any(not KEY.fullmatch(k) or v != wazuh.PROJECT + "_" + k for k, v in volumes.items())
            or set(files) != {"stack.tar", "retired.json", *(k + ".tar" for k in volumes)}
            or {p.name for p in folder.iterdir()} != set(files) | {MANIFEST}):
        raise ValueError("Invalid backup image, volume or file mapping.")
    for name, value in files.items():
        path = folder / name
        if path.is_symlink() or not path.is_file() or not bundle.DIGEST.fullmatch(value) or bundle.sha512(path) != value:
            raise ValueError("Backup component digest mismatch.")
        if name.endswith(".tar"):
            safe_archive(path, config=name == "stack.tar")
    return data


def restore(folder, digest, docker, home=None):
    home = wazuh.HOME if home is None else Path(home)
    folder = Path(folder)
    wazuh.private_directory(home.parent)
    stopped(docker)
    if (home.exists() or home.is_symlink() or (home.parent / "enrollment").exists()
            or project_containers(docker, wazuh.PROJECT, all=True) or any(n.startswith(wazuh.PROJECT + "_") for n in volume_names(docker))):
        raise ValueError("Restore requires an unused target with no managed configuration or volumes.")
    data = verify(folder, digest)
    if docker.platform() != data["platform"]:
        raise ValueError("Backup platform mismatch.")
    docker.verify_images(data["images"], data["platform"])
    version = wazuh.STACK_RELEASES[data["revision"]]
    image = data["images"][f"wazuh/wazuh-manager:{version}"]
    # Stage the complete bytes privately before validating extraction, preventing
    # media replacement between digest verification and restore.
    import shutil
    with tempfile.TemporaryDirectory(prefix="wazuh-restore-", dir=home.parent) as tmp:
        root = Path(tmp)
        staging = root / "media"
        staging.mkdir(mode=0o700)
        for name in (*data["files"], MANIFEST):
            with (folder / name).open("rb") as incoming, (staging / name).open("xb") as output:
                shutil.copyfileobj(incoming, output, 1024 * 1024)
        verify(staging, digest)
        stack = root / "stack"
        stack.mkdir(mode=0o700)
        tar_command(docker, image, stack, staging / "stack.tar", restore=True, kind="bind")
        if wazuh.stack_revision(stack) != data["revision"] or config_volumes(docker, stack) != data["volumes"]:
            raise ValueError("Backup configuration does not match volume manifest.")
        journal = root / "enrollment"
        journal.mkdir(mode=0o700)
        records = json.loads((staging / "retired.json").read_text())
        if not isinstance(records, list) or len(records) > 10000:
            raise ValueError("Invalid lifecycle backup.")
        for record in records:
            if not isinstance(record, dict) or not re.fullmatch(r"\d{3,8}", str(record.get("agent_id", ""))):
                raise ValueError("Invalid lifecycle backup record.")
            private_write(journal / ("retired-" + record["agent_id"] + ".json"), json.dumps(record).encode())
        lifecycle_records(stack)
        stopped(docker)
        for key, name in data["volumes"].items():
            if name in volume_names(docker):
                raise ValueError("Concurrent existing volume; no overwrite attempted.")
            docker.run("volume", "create", "--label", "com.docker.compose.project=" + wazuh.PROJECT,
                       "--label", "com.docker.compose.volume=" + key, name)
            inspect_volume(docker, key, name)
            tar_command(docker, image, name, staging / (key + ".tar"), restore=True)
        if home.exists() or (home.parent / "enrollment").exists():
            raise ValueError("Concurrent configuration appeared; no overwrite attempted.")
        journal.rename(home.parent / "enrollment")
        stack.rename(home)
    print("Managed Wazuh configuration and volumes restored. Services remain stopped. Verify local connection before startup.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("backup", "verify", "restore"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--sha512")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        if args.action == "verify":
            verify(args.directory, args.sha512)
            print("Verified private Wazuh backup.")
        elif args.action == "backup" and args.apply:
            print("Save this backup catalog SHA-512 separately:", backup(args.directory, bundle.LocalDocker()))
        elif args.action == "restore" and args.apply:
            restore(args.directory, args.sha512, bundle.LocalDocker())
        else:
            raise ValueError("Backup and restore require --apply.")
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, tarfile.TarError):
        parser.exit(1, "Managed Wazuh backup/restore did not complete. Retain all original and newly created state; inspect locally.\n")


if __name__ == "__main__":
    main()
