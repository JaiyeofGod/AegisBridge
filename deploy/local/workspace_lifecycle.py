"""Local desktop workspace controls. No remote access, image pulls or volume deletion."""
import hashlib
import json
import os
import re
import secrets
import shutil
import tarfile
import tempfile
import subprocess
from pathlib import Path, PurePosixPath

import start
from deploy.local import install_wizard as wizard, offline_bundle as bundle

MARKER = "verified-images.json"


def remember(root, manifest):
    marker = root / MARKER
    payload = json.dumps({k: manifest[k] for k in ("platform", "images", "configuration")}, sort_keys=True) + "\n"
    if wizard.linked(marker):
        raise wizard.SetupError("Refusing linked image identity marker.")
    if marker.exists():
        if marker.read_text() != payload:
            raise wizard.SetupError("Installed image identities differ; a verified upgrade is required.")
    else:
        start.private_write(marker, payload)


def installed(root, mode, docker, check_images=True):
    if mode not in wizard.URLS:
        raise wizard.SetupError("Choose Live or Demo.")
    path = root / (".env.aegis-" + mode + ".local")
    if not path.is_file() or wizard.linked(path):
        raise wizard.SetupError("No wizard-installed workspace found.")
    wizard.bind_engine(root, docker)
    for name in bundle.CONFIGS:
        if not (root / name).is_file():
            raise wizard.SetupError("Installation configuration is incomplete.")
    wizard.copy_configs(root)
    path = wizard.state_env(root, mode, docker)
    marker = root / MARKER
    if not marker.is_file() or wizard.linked(marker):
        raise wizard.SetupError("Re-verify the original image bundle once before using workspace controls.")
    manifest = json.loads(marker.read_text())
    if (set(manifest) != {"platform", "images", "configuration"}
            or set(manifest["images"]) != set(bundle.IMAGES)
            or manifest["configuration"] != bundle.config_hashes()
            or any(not bundle.IMAGE_ID.fullmatch(value) for value in manifest["images"].values())):
        raise wizard.SetupError("Installed image verification information is invalid.")
    if check_images:
        if manifest["platform"] != docker.platform():
            raise wizard.SetupError("Installed image platform differs.")
        docker.verify_images(manifest["images"], manifest["platform"])
    run = wizard.compose_runner(root, mode, path, docker)
    try:
        start.verify_offline_config(mode, run, docker, wizard.managed_mode(mode, path))
    except SystemExit:
        raise wizard.SetupError("Installed workspace is not configured for offline operation.") from None
    return run, manifest


def reset_account(root, run, credentials):
    if not credentials or not re.fullmatch(r"[0-9a-fA-F]{64}", credentials.get("key", "")):
        raise wizard.SetupError("Enter the current 64-character recovery key.")
    password = credentials.get("password", "")
    email = credentials.get("email", "").strip()
    if not 12 <= len(password) <= 1024 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise wizard.SetupError("Enter your local email and a password of at least 12 characters.")
    if run(wizard.ACCOUNT + ["status"]).stdout.strip() != "ready":
        raise wizard.SetupError("A ready Live account is required.")
    folder = root / "recovery"
    wizard.directory(folder, private=True)
    recovery = folder / ("recovery-" + secrets.token_hex(8) + ".txt")
    new_key = secrets.token_hex(32)
    start.private_write(recovery, new_key + "\n")
    try:
        run(wizard.ACCOUNT + ["reset"], input=json.dumps(
            dict(email=email, password=password, key=credentials["key"], new_key=new_key)))
    except subprocess.CalledProcessError:
        raise wizard.SetupError("Password recovery failed. Existing and pending recovery files were retained.") from None
    return str(recovery)


def backup(root, mode, docker, run, manifest):
    """Cold application backup. No Wazuh volumes; no upload or external services."""
    if run(["ps", "--status", "running", "--services"]).stdout.strip():
        raise wizard.SetupError("Stop this workspace before making a consistent backup.")
    parent = root.parent / "backups"
    wizard.directory(parent, private=True)
    destination = parent / (mode + "-" + secrets.token_hex(12))
    wizard.directory(destination, private=True)
    env = root / (".env.aegis-" + mode + ".local")
    start.private_write(destination / "workspace.env", env.read_text("ascii"))
    # Local recovery keys are sensitive; preserve them in this private backup.
    if mode == "live":
        recovery = root / "recovery"
        if wizard.linked(recovery) or not recovery.is_dir():
            raise wizard.SetupError("Missing private recovery directory.")
        out = destination / "recovery"
        wizard.directory(out, private=True)
        for file in recovery.glob("recovery-*.txt"):
            if wizard.linked(file) or not file.is_file():
                raise wizard.SetupError("Refusing linked recovery file.")
            start.private_write(out / file.name, file.read_text("ascii"))
    for suffix in ("db", "objects"):
        volume = wizard.volume_names(root, mode)[suffix]
        details = json.loads(docker.run("volume", "inspect", volume))[0]
        if (details.get("Name") != volume or details.get("Driver") != "local"
                or details.get("Options") or (details.get("Labels") or {}).get("com.docker.compose.project") != "aegisbridge-" + mode):
            raise wizard.SetupError("Unexpected workspace volume; no backup attempted.")
        # Stream a tar of a read-only volume through the local engine. No bind
        # mount to an arbitrary destination and no shell, credentials or network.
        path = destination / (suffix + ".tar")
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as file:
            # Use the already verified immutable image ID, not a mutable tag.
            subprocess.run([*docker.command, "run", "--rm", "--pull", "never",
                            "--network", "none", "--read-only", "--user", "0:0",
                            "--mount", "type=volume,src=" + volume + ",dst=/data,readonly",
                            "--entrypoint", "tar", manifest["images"]["postgres:18"],
                            "-C", "/data", "-cf", "-", "."], stdout=file, stderr=subprocess.PIPE,
                           env=docker.env, check=True, **docker.process_options)
            file.flush()
            os.fsync(file.fileno())
    metadata = {"format": 1, "mode": mode, "images": manifest,
                "files": {str(p.relative_to(destination)).replace(os.sep, "/"): bundle.sha512(p)
                          for p in destination.rglob("*") if p.is_file()}}
    start.private_write(destination / "backup.json", json.dumps(metadata, sort_keys=True) + "\n")
    return str(destination)


def validate_archive(path):
    # Reject symlinks, devices, traversal and hard links before Docker extracts.
    with tarfile.open(path, "r:") as archive:
        for member in archive:
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts or not (member.isfile() or member.isdir()):
                raise wizard.SetupError("Unsafe backup archive entry.")


def restore(root, folder, digest, docker):
    """Restore application backup only into a previously unused workspace."""
    root, folder = Path(root), Path(folder)
    metadata_path = folder / "backup.json"
    if not bundle.DIGEST.fullmatch(digest.lower()) or wizard.linked(metadata_path) or not metadata_path.is_file() or metadata_path.stat().st_size > 65536:
        raise wizard.SetupError("Supply the separately saved backup manifest SHA-512.")
    raw = metadata_path.read_bytes()
    if len(raw) > 65536 or hashlib.sha512(raw).hexdigest() != digest.lower():
        raise wizard.SetupError("Backup manifest does not match.")
    metadata = json.loads(raw)
    mode, manifest, files = metadata["mode"], metadata["images"], metadata["files"]
    if (type(metadata["format"]) is not int or metadata["format"] != 1 or mode not in wizard.URLS
            or set(manifest) != {"platform", "images", "configuration"}
            or set(manifest["images"]) != set(bundle.IMAGES) or manifest["configuration"] != bundle.config_hashes()
            or manifest["platform"] != docker.platform() or not isinstance(files, dict)
            or not {"workspace.env", "db.tar", "objects.tar"}.issubset(files)):
        raise wizard.SetupError("Backup version, platform or files are incompatible.")
    for name, checksum in files.items():
        if (name not in ("workspace.env", "db.tar", "objects.tar")
                and (mode != "live" or not re.fullmatch(r"recovery/recovery-[0-9a-f]+\.txt", name))):
            raise wizard.SetupError("Unexpected backup file.")
        if not bundle.DIGEST.fullmatch(checksum):
            raise wizard.SetupError("Invalid backup file digest.")
    if mode == "live" and not any(name.startswith("recovery/") for name in files):
        raise wizard.SetupError("Live backup is missing recovery files.")
    docker.verify_images(manifest["images"], manifest["platform"])
    with wizard.locked_state(root):
        from deploy.local import workspace_upgrade
        workspace_upgrade.require_idle(root)
        path = root / (".env.aegis-" + mode + ".local")
        if path.exists() or wizard.linked(path):
            raise wizard.SetupError("Restore requires an unused workspace. Existing data will not be overwritten.")
        wizard.detect_existing(docker, "aegisbridge-" + mode)
        with tempfile.TemporaryDirectory(prefix="restore-", dir=root) as temp:
            stage = Path(temp)
            for name, checksum in files.items():
                source = folder / name
                if wizard.linked(source) or wizard.linked(source.parent) or not source.is_file():
                    raise wizard.SetupError("Missing or linked backup file.")
                destination = stage / name
                destination.parent.mkdir(exist_ok=True)
                with source.open("rb") as incoming, destination.open("xb") as out:
                    shutil.copyfileobj(incoming, out, 1024 * 1024)
                if bundle.sha512(destination) != checksum:
                    raise wizard.SetupError("Backup file SHA-512 mismatch.")
            for suffix in ("db", "objects"):
                validate_archive(stage / (suffix + ".tar"))
            # Check all input before creating Docker volumes. Environment values
            # must be exactly the private, offline configuration produced by the wizard.
            content = (stage / "workspace.env").read_text("ascii")
            entries = {}
            for line in content.splitlines():
                key, value = line.split("=", 1)
                if key in entries:
                    raise wizard.SetupError("Duplicate backup environment key.")
                entries[key] = value
            prefix = mode.upper()
            required = {prefix + "_" + key for key in ("DB", "SESSION", "STORAGE")}
            flags = {"LIVE_FEEDS", "LIVE_WAZUH", "LIVE_FINDINGS", "LIVE_MONITORING"} if mode == "live" else set()
            if mode == "demo":
                required.add("DEMO_ADMIN")
            if (set(entries) != required | flags
                    or any(not re.fullmatch("[0-9a-f]{64}", entries[k]) for k in required)
                    or any(entries[k] != "false" for k in flags)):
                raise wizard.SetupError("Backup does not contain a supported offline workspace configuration.")
            wizard.bind_engine(root, docker)
            wizard.copy_configs(root)
            remember(root, manifest)
            if mode == "live":
                recovery = root / "recovery"
                if recovery.exists() or wizard.linked(recovery):
                    raise wizard.SetupError("Existing recovery files must not be overwritten.")
                wizard.directory(recovery, private=True)
                for name in files:
                    if name.startswith("recovery/"):
                        key = (stage / name).read_text("ascii")
                        if not re.fullmatch(r"[0-9a-fA-F]{64}\n?", key):
                            raise wizard.SetupError("Invalid recovery file.")
                        start.private_write(root / name, key)
            # Do not start the application until both verified archives have restored.
            # A failed restoration retains partial resources, requiring explicit local recovery.
            for suffix in ("db", "objects"):
                volume = "aegisbridge-" + mode + "_" + suffix
                docker.run("volume", "create", "--label", "com.docker.compose.project=aegisbridge-" + mode,
                           "--label", "com.docker.compose.volume=" + suffix, volume)
                with (stage / (suffix + ".tar")).open("rb") as file:
                    subprocess.run([*docker.command, "run", "--rm", "-i", "--pull", "never",
                        "--network", "none", "--read-only", "--user", "0:0",
                        "--mount", "type=volume,src=" + volume + ",dst=/data,volume-nocopy",
                        "--entrypoint", "tar", manifest["images"]["postgres:18"],
                        "-C", "/data", "-xf", "-"], stdin=file, stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=docker.env, check=True, **docker.process_options)
            start.private_write(path, content)
    return {"message": "Application backup restored. Select " + mode + " and Start to verify the workspace."}


def setup_monitoring(root, folder, digest, docker):
    from deploy.local import offline_wazuh, wazuh

    root = Path(root)
    if not root.is_dir() or wizard.linked(root):
        raise wizard.SetupError("Install a Live workspace first.")
    with wizard.locked_state(root):
        from deploy.local import workspace_upgrade
        workspace_upgrade.require_idle(root)
        run, _ = installed(root, "live", docker)
        path = root / ".env.aegis-live.local"
        home = root / "wazuh"
        # Use a separate private state directory; an existing source-based
        # monitoring stack is never taken over. Retry only this wizard's stack.
        if home.exists():
            if wizard.linked(home) or not (home / "offline-images.json").is_file():
                raise wizard.SetupError("Existing Wazuh configuration is not a verified wizard stack.")
            _, selected = offline_wazuh.verify_media(folder, digest, docker)
            if json.loads((home / "offline-images.json").read_text()) != selected:
                raise wizard.SetupError("Wazuh media differs; an explicit upgrade is required.")
        else:
            offline_wazuh.prepare(folder, digest, docker, home)
        offline_wazuh.start(docker, home)
        # Only after Wazuh starts, stop the application to update its private
        # worker connection. Do not alter any existing non-managed integration.
        original = path.read_text()
        values = wazuh.connection_values(json.loads((home / "credentials.json").read_text()))
        updated = wazuh.connected_env(original, values)
        run(["stop"])
        wazuh.install_ca(root, home / "config/wazuh_indexer_ssl_certs/root-ca.pem")
        wazuh.replace_live_env(path, original, updated)
        run = wizard.compose_runner(root, "live", path, docker)
        start.verify_offline_config("live", run, docker, True)
        run(["up", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "480"])
        start.post_deploy("live", run)
        # Fresh Wazuh may not have an alert index yet; report actual readiness.
        try:
            run(["exec", "-T", "worker", "/app/apps/api/.venv/bin/python", "-m", "app.services.local_wazuh"])
        except subprocess.CalledProcessError:
            return {"message": "Wazuh connected locally, but the alert index is not ready. Retry monitoring setup after initialization."}
        return {"message": "Offline monitoring connection verified.", "url": wizard.URLS["live"]}


def execute(root, mode, action, docker=None, credentials=None):
    root = Path(root)
    if not root.is_dir() or wizard.linked(root):
        raise wizard.SetupError("No wizard-managed installation exists.")
    docker = docker or bundle.LocalDocker()
    if action not in {"start", "stop", "status", "uninstall", "reset", "backup"}:
        raise wizard.SetupError("Unknown workspace action.")
    with wizard.locked_state(root):
        from deploy.local import workspace_upgrade
        workspace_upgrade.require_idle(root)
        run, manifest = installed(root, mode, docker, action in {"start", "reset", "backup"})
        if action == "status":
            running = run(["ps", "--status", "running", "--services"]).stdout.splitlines()
            return {"message": f"{len(running)} local services running."}
        if action == "stop":
            run(["stop"])
            if (root / "wazuh/offline-images.json").is_file() and mode == "live":
                from deploy.local import offline_wazuh
                offline_wazuh.command(docker, root / "wazuh", "stop")
            return {"message": "Workspace stopped. All data retained."}
        if action == "uninstall":
            run(["down", "--remove-orphans"])
            if (root / "wazuh/offline-images.json").is_file() and mode == "live":
                from deploy.local import offline_wazuh
                offline_wazuh.command(docker, root / "wazuh", "down", "--remove-orphans")
            return {"message": "Workspace containers removed. Data, image cache and recovery files retained."}
        if action == "backup":
            if wizard.managed_mode(mode, root / (".env.aegis-" + mode + ".local")):
                raise wizard.SetupError("Combined Wazuh and application backup is not yet supported; no partial backup created.")
            path = backup(root, mode, docker, run, manifest)
            return {"message": "Private application backup created: " + path + "\nSave manifest SHA-512 separately: " + bundle.sha512(Path(path) / "backup.json")}
        if action == "reset":
            if mode != "live":
                raise wizard.SetupError("Recovery applies only to Live.")
            return {"message": "Password reset. Save the new private recovery file: " + reset_account(root, run, credentials)}
        if wizard.managed_mode(mode, root / (".env.aegis-" + mode + ".local")):
            from deploy.local import offline_wazuh
            offline_wazuh.start(docker, root / "wazuh")
        run(["up", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "480"])
        if mode == "live" and run(wizard.ACCOUNT + ["status"]).stdout.strip() != "ready":
            raise wizard.SetupError("Complete first account setup before opening Live.")
        try:
            start.post_deploy(mode, run)
        except SystemExit:
            raise wizard.SetupError("Workspace verification failed; no volumes removed.") from None
        return {"message": "Workspace ready.", "url": wizard.URLS[mode]}

