"""Offline graphical setup engine. No endpoint or Wazuh installation in this preview."""
import json
import os
import re
import secrets
import subprocess
from contextlib import contextmanager
from pathlib import Path

import start
from deploy.local import offline_bundle as bundle, prerequisites

ACCOUNT = ["exec", "-T", "api", "/app/apps/api/.venv/bin/python", "-m", "app.local_account"]
URLS = {"live": "http://127.0.0.1:8788", "demo": "http://127.0.0.1:8787"}
DEMO_EMAIL = "amara.okonkwo@aegisbridge.example"


class SetupError(ValueError):
    """Safe, user-facing errors (never raw Docker commands or logs)."""


def default_state():
    return Path.home() / ".aegisbridge" / "desktop-install"


def linked(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def directory(path, private=False):
    if linked(path):
        raise SetupError("Installation path must not be a symbolic link or junction.")
    path.mkdir(mode=0o700 if private else 0o755, exist_ok=True)
    if not path.is_dir() or linked(path):
        raise SetupError("Installation path is not a regular directory.")
    if private and os.name != "nt":
        st = path.stat()
        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise SetupError("Installation directory must be owned by you and private.")


@contextmanager
def locked_state(root):
    """Persistent OS-released lock; interrupted upgrades can be recovered.

    Legacy setup executables used file existence as the lock. Refuse any old
    lock rather than automatically removing their potentially active sentinel.
    Keeping the new file also prevents an older executable from concurrent use.
    """
    directory(root.parent)
    directory(root, private=True)
    lock = root / ".setup.lock"
    marker = b"AegisBridge advisory lock v2\n"
    if linked(lock):
        raise SetupError("Refusing linked installation lock.")
    flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(lock, flags | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        if not lock.is_file() or linked(lock):
            raise SetupError("Invalid setup lock.") from None
        fd = os.open(lock, flags)
    else:
        try:
            os.write(fd, marker)
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            raise
    acquired = False
    try:
        if os.name != "nt":
            stat = os.fstat(fd)
            if stat.st_uid != os.getuid() or stat.st_mode & 0o077:
                raise SetupError("Setup lock is not private.")
        os.lseek(fd, 0, os.SEEK_SET)
        if os.read(fd, len(marker) + 1) != marker:
            raise SetupError("A legacy setup lock exists. Close the older wizard before recovering its lock.")
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SetupError("Another setup may be running. Close it before retrying.") from None
        acquired = True
        yield
    finally:
        try:
            if acquired:
                os.lseek(fd, 0, os.SEEK_SET)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def bind_engine(root, docker):
    """Prevent resuming installation against a different local daemon."""
    info = json.loads(docker.run("info", "--format", "{{json .}}"))
    identity = info.get("ID")
    if not isinstance(identity, str) or not identity:
        raise SetupError("Could not identify the local Docker engine.")
    marker = root / "engine.json"
    expected = {"engine": identity, "socket": docker.host}
    if linked(marker):
        raise SetupError("Refusing a linked installation marker.")
    if marker.exists():
        if not marker.is_file() or json.loads(marker.read_text(encoding="ascii")) != expected:
            raise SetupError("This installation belongs to another local Docker engine.")
    else:
        # Missing binding in an existing installation must not be silently recreated.
        if any((root / (".env.aegis-" + mode + ".local")).exists() for mode in URLS):
            raise SetupError("Installation engine marker is missing; recovery is required.")
        start.private_write(marker, json.dumps(expected, ensure_ascii=True) + "\n")


def copy_configs(root):
    current = root
    for part in ("deploy", "local"):
        current = current / part
        directory(current)
    for name in bundle.CONFIGS:
        source, destination = bundle.ROOT / name, root / name
        raw = source.read_bytes()
        if linked(destination):
            raise SetupError("Refusing a linked configuration file.")
        if destination.exists():
            if not destination.is_file() or destination.read_bytes() != raw:
                raise SetupError("Installed configuration differs. An explicit upgrade or migration is required.")
        else:
            # Only bundled, known configuration bytes. Never execute a user's selected
            # Compose file; the selected removable bundle contains image data only.
            with destination.open("xb") as file:
                file.write(raw)
    directory(root / "deploy/local/certs")


def validate_live(name, organization, email, password, confirmation):
    name, organization, email = name.strip(), organization.strip(), email.strip()
    if not (1 <= len(name) <= 200 and 1 <= len(organization) <= 200):
        raise SetupError("Enter a name and workspace (1–200 characters each).")
    if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise SetupError("Enter a valid local account email.")
    if not 12 <= len(password) <= 1024 or password != confirmation:
        raise SetupError("Use a password of 12–1024 characters and matching confirmation.")
    return {"name": name, "organization": organization, "email": email, "password": password}


def detect_existing(docker, project):
    volumes = docker.run("volume", "ls", "--format", "{{.Name}}").splitlines()
    containers = docker.run("ps", "-a", "--filter", "label=com.docker.compose.project=" + project,
                            "--format", "{{.ID}}").splitlines()
    networks = docker.run("network", "ls", "--format", "{{.Name}}").splitlines()
    if (containers or any(name.startswith(project + "_") for name in volumes)
            or any(name.startswith(project + "_") for name in networks)):
        raise SetupError("An existing workspace was found outside this wizard. No takeover attempted; use its original launcher.")


def state_env(root, mode, docker):
    path = root / (".env.aegis-" + mode + ".local")
    if linked(path):
        raise SetupError("Refusing a linked environment file.")
    if not path.exists():
        detect_existing(docker, "aegisbridge-" + mode)
        prefix = mode.upper()
        keys = ("DB", "SESSION", "STORAGE", "ADMIN") if mode == "demo" else ("DB", "SESSION", "STORAGE")
        data = "".join(f"{prefix}_{key}={secrets.token_hex(32)}\n" for key in keys)
        if mode == "live":
            data += "LIVE_FEEDS=false\nLIVE_WAZUH=false\nLIVE_FINDINGS=false\nLIVE_MONITORING=false\n"
        start.private_write(path, data)
    if not path.is_file():
        raise SetupError("Installation environment is not a regular file.")
    if os.name != "nt" and (path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077):
        raise SetupError("Installation environment must be private.")
    return path


def managed_mode(mode, path):
    if mode != "live":
        return False
    return "LIVE_MANAGED_WAZUH=true" in path.read_text().splitlines()


def volume_names(root, mode):
    """Only locally generated immutable volume generation names are accepted."""
    base = "aegisbridge-" + mode + "_"
    marker = root / ("volumes-" + mode + ".json")
    if linked(marker):
        raise SetupError("Refusing linked volume generation marker.")
    if not marker.exists():
        return {suffix: base + suffix for suffix in ("db", "objects")}
    names = json.loads(marker.read_text())
    if (not isinstance(names, dict) or set(names) != {"db", "objects"}
            or any(not isinstance(name, str) or not re.fullmatch(re.escape(base + suffix)
                      + r"(?:_gen_[0-9a-f]{24})?", name) for suffix, name in names.items())):
        raise SetupError("Invalid volume generation marker.")
    return names


def generation_override(root, mode):
    # Compose accepts JSON configuration. Fixed validated names only; no input
    # Compose files, external commands, container paths or arbitrary mounts.
    names = volume_names(root, mode)
    default = {suffix: "aegisbridge-" + mode + "_" + suffix for suffix in names}
    if names == default:
        return None
    path = root / ("compose-volumes-" + mode + ".json")
    if linked(path):
        raise SetupError("Refusing linked volume override.")
    raw = json.dumps({"volumes": {suffix: {"name": name, "external": True}
                                 for suffix, name in names.items()}}, sort_keys=True)
    if path.exists():
        if not path.is_file() or path.read_text() != raw:
            raise SetupError("Volume override differs from the verified generation.")
    else:
        start.private_write(path, raw)
    return path


def compose_runner(root, mode, path, docker):
    file = root / "deploy/local" / ("live.yaml" if mode == "live" else "compose.yaml")
    command = [*docker.command, "compose", "--project-name", "aegisbridge-" + mode,
               "--env-file", str(path), "-f", str(file)]
    override = generation_override(root, mode)
    if override:
        command += ["-f", str(override)]
    if path.is_file() and managed_mode(mode, path):
        command += ["-f", str(root / "deploy/local/managed-wazuh.yaml")]
    environment = {k: v for k, v in docker.env.items() if not k.startswith(("LIVE_", "DEMO_", "COMPOSE_"))}
    environment["LIVE_INTERNAL"] = "true"
    def run(parts, **kwargs):
        # Capture diagnostics even on failure: Docker's resolved config and auth
        # commands can contain secrets. Do not send them to the GUI or console.
        kwargs.pop("capture_output", None)
        return subprocess.run(command + list(parts), cwd=root, env=environment, check=True,
                              text=True, capture_output=True, **getattr(docker, "process_options", {}), **kwargs)
    return run


def setup_account(root, run, credentials):
    state = run(ACCOUNT + ["status"], capture_output=True).stdout.strip()
    if state == "ready":
        return None
    if state != "empty":
        raise SetupError("Could not verify account setup state.")
    if credentials is None:
        raise SetupError("The workspace is ready for its first account. Enter your account details and retry.")
    recovery_dir = root / "recovery"
    directory(recovery_dir, private=True)
    recovery = recovery_dir / ("recovery-" + secrets.token_hex(8) + ".txt")
    data = {**credentials, "new_key": secrets.token_hex(32)}
    start.private_write(recovery, data["new_key"] + "\n")
    # Persist key before DB transaction. On failure leave pending file intact.
    try:
        run(ACCOUNT + ["setup"], input=json.dumps(data))
    except subprocess.CalledProcessError:
        raise SetupError("Account setup did not complete. A pending recovery file was retained; check your details and retry.") from None
    if run(ACCOUNT + ["status"], capture_output=True).stdout.strip() != "ready":
        raise SetupError("Account setup could not be confirmed. Retain the recovery file and retry.")
    return str(recovery)


def install(root, mode, image_dir, digest, credentials, progress=lambda _: None, docker=None):
    """Explicitly authorized install. Never removes volumes or updates images."""
    if mode not in URLS:
        raise SetupError("Choose Live or Demo.")
    root = Path(root)
    docker = docker or bundle.LocalDocker()
    docker.platform()
    docker.run("compose", "version")
    manifest = bundle.read_manifest(Path(image_dir), digest)
    progress("Local container engine and manifest checked.")
    with locked_state(root):
        from deploy.local import workspace_upgrade
        workspace_upgrade.require_idle(root)
        # Reject existing installations before downloading/loading any images.
        path = root / (".env.aegis-" + mode + ".local")
        if not path.exists():
            detect_existing(docker, "aegisbridge-" + mode)
            if mode == "live" and credentials is None:
                raise SetupError("Enter your first administrator account before installing.")
        try:
            prerequisites.check(docker, manifest)
        except ValueError as error:
            raise SetupError(str(error)) from None
        bind_engine(root, docker)
        copy_configs(root)
        # Exact existing image IDs may be reused without copying a multi-GB archive.
        existing = docker.images()
        if all(existing.get(name) == ident for name, ident in manifest["images"].items()):
            docker.verify_images(manifest["images"], manifest["platform"])
        else:
            progress("Verifying and importing local application images. This can take several minutes.")
            bundle.import_bundle(Path(image_dir), digest, docker)
        if docker.platform() != manifest["platform"]:
            raise SetupError("Image bundle does not match the local engine.")
        # Verify exact identities immediately before starting services.
        docker.verify_images(manifest["images"], manifest["platform"])
        from deploy.local.workspace_lifecycle import remember
        remember(root, manifest)
        path = state_env(root, mode, docker)
        run = compose_runner(root, mode, path, docker)
        managed = managed_mode(mode, path)
        if managed:
            from deploy.local import offline_wazuh
            offline_wazuh.start(docker, root / "wazuh")
        try:
            start.verify_offline_config(mode, run, docker, managed)
        except SystemExit:
            raise SetupError("Effective configuration is not safe for offline startup.") from None
        progress("Starting local services without image pulls or builds.")
        run(["up", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "480"])
        recovery = setup_account(root, run, credentials) if mode == "live" else None
        progress("Checking local web, database, storage and access controls.")
        try:
            start.post_deploy(mode, run)
        except SystemExit:
            raise SetupError("Local services started but verification failed. No volumes were removed.") from None
        result = {"url": URLS[mode], "recovery": recovery}
        if mode == "demo":
            result["email"] = DEMO_EMAIL
            result["password"] = next(line.split("=", 1)[1] for line in path.read_text().splitlines()
                                      if line.startswith("DEMO_ADMIN="))
        return result

