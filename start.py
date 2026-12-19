"""Launch isolated AegisBridge workspaces from a local Docker host."""

import argparse
import getpass
import json
import os
import secrets
import subprocess
import sys
import warnings
from pathlib import Path

from deploy.local.offline_bundle import LocalDocker
from deploy.local.verify import post_deploy
from deploy.local.wazuh import CertificateConnectionError, ensure_ca_directory

ROOT = Path(__file__).resolve().parent
LIVE = ROOT / ".env.aegis-live.local"
DEMO = ROOT / ".env.aegis-demo.local"


def private_write(path, content):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())


def initialize(path):
    prefix = "LIVE" if path == LIVE else "DEMO"
    names = ["DB", "SESSION", "STORAGE"]
    if path == DEMO:
        names.append("ADMIN")
    content = "".join(f"{prefix}_{name}={secrets.token_hex(32)}\n" for name in names)
    if path == LIVE:
        content += "LIVE_FEEDS=false\nLIVE_WAZUH=false\nLIVE_INDEXER=\nLIVE_READER=\nLIVE_PASSWORD=\n"
        content += "LIVE_FINDINGS=false\nLIVE_MONITORING=false\nLIVE_MANAGER=\nLIVE_MANAGER_USER=\nLIVE_MANAGER_PASSWORD=\n"
    try:
        private_write(path, content)
    except FileExistsError:
        pass


def account(run, reset=False):
    command = [
        "exec",
        "-T",
        "api",
        "/app/apps/api/.venv/bin/python",
        "-m",
        "app.local_account",
    ]
    if not reset:
        state = run(command + ["status"], capture_output=True).stdout.strip()
        if state == "ready":
            return
        if state != "empty":
            sys.exit("Could not verify setup status.")
        print("Create your local administrator")
    if not sys.stdin.isatty():
        sys.exit("Open an interactive terminal to continue.")
    data = {"email": input("Email: ").strip()}
    warnings.simplefilter("error", getpass.GetPassWarning)
    if reset:
        data["key"] = getpass.getpass("Current recovery key: ").strip()
    else:
        data["name"] = input("Your name: ")
        data["organization"] = input("Organization or workspace: ")
    password = getpass.getpass("New password (12–1024 characters): ")
    if not 12 <= len(password) <= 1024 or password != getpass.getpass(
        "Confirm password: "
    ):
        sys.exit("Check password length and confirmation. No changes saved.")
    data["password"] = password
    data["new_key"] = secrets.token_hex(32)
    folder = Path.home() / ".aegisbridge"
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / f"recovery-{secrets.token_hex(6)}.txt"
    # A fresh file is durable before the transaction. Never overwrite the previous key.
    private_write(path, data["new_key"] + "\n")
    print(f"Pending recovery file: {path}")
    run(command + ["reset" if reset else "setup"], input=json.dumps(data))
    print(f"Active recovery file: {path}")
    print("Move this file to secure offline storage. Keep it private.")
    if reset:
        print("Previous key invalidated and sessions revoked.")


def verify_offline_config(mode, run, docker, managed):
    """Validate Compose's effective values, not the raw dotenv spelling."""
    try:
        config = json.loads(run(["config", "--format", "json"], capture_output=True).stdout)
        if config["networks"]["default"].get("internal") is not True:
            raise ValueError("backend network is not internal")
        for service in ("api", "worker", "scheduler") if mode == "live" else ("api", "worker"):
            settings = config["services"][service]["environment"]
            if any(settings.get(key) != "false" for key in (
                "VULNERABILITY_SYNC_ENABLED", "THREAT_INTEL_SYNC_ENABLED"
            )):
                raise ValueError("public intelligence is enabled")
            if mode == "live":
                if settings.get("LOCAL_MANAGER"):
                    raise ValueError("unmanaged Wazuh manager")
                enabled = settings.get("WAZUH_ENABLED")
                if enabled not in ("true", "false"):
                    raise ValueError("ambiguous Wazuh configuration")
                if enabled == "true" and (
                    not managed
                    or settings.get("WAZUH_INDEXER_URL") != "https://wazuh.indexer:9200"
                    or settings.get("WAZUH_VERIFY_TLS") != "true"
                ):
                    raise ValueError("Wazuh is not the managed local indexer")
        if managed:
            network = json.loads(docker.run("network", "inspect", "aegisbridge-wazuh-link"))[0]
            if network.get("Internal") is not True or (network.get("Labels") or {}).get(
                "aegisbridge.managed"
            ) != "true":
                raise ValueError("managed connection is not internal")
    except (ValueError, KeyError, TypeError, IndexError, subprocess.CalledProcessError):
        # Compose config contains secrets; never print the resolved configuration.
        sys.exit("Offline startup refused: effective networking or integration settings are not local-only.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        nargs="?",
        default="start",
        choices=["start", "stop", "logs", "status", "password", "reset", "test", "check-wazuh"],
    )
    parser.add_argument("--mode", choices=["live", "demo"])
    parser.add_argument("--offline", action="store_true", help="Start using existing local images only; do not rebuild or pull.")
    args = parser.parse_args()
    action = args.action
    if args.offline and action != "start":
        parser.error("--offline is only supported for start")
    mode = args.mode
    if mode is None and action == "start" and sys.stdin.isatty():
        mode = input("Choose workspace [live/demo] (live): ").strip().lower() or "live"
        if mode not in ("live", "demo"):
            sys.exit("Choose live or demo.")
    mode = mode or (
        "demo"
        if action == "password" or (not LIVE.exists() and action != "start")
        else "live"
    )
    live = mode == "live"
    if action == "check-wazuh" and not live:
        sys.exit("Wazuh connection checks require the Live workspace.")
    path = LIVE if live else DEMO
    if action == "start":
        if args.offline:
            try:
                offline_docker = LocalDocker()
            except (ValueError, OSError, subprocess.CalledProcessError):
                sys.exit("Offline startup requires a verified local Docker context.")
        initialize(path)
    if not path.is_file():
        sys.exit(
            f"Run python3 start.py --mode {mode} first or restore your configuration."
        )
    if action == "password":
        if live:
            sys.exit(
                "Passwords are not retrievable. Use python3 start.py reset --mode live."
            )
        for line in path.read_text(encoding="ascii").splitlines():
            if line.startswith("DEMO_ADMIN="):
                print(line.split("=", 1)[1])
                return
        sys.exit("No demo password found.")
    config = ROOT / "deploy/local" / ("live.yaml" if live else "compose.yaml")
    command = [
        "docker",
        "compose",
        "--project-name",
        f"aegisbridge-{mode}",
        "--env-file",
        str(path),
        "-f",
        str(config),
    ]
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("LIVE_", "DEMO_", "COMPOSE_"))
    }
    if args.offline:
        command = offline_docker.command + command[1:]
        env = {k: v for k, v in offline_docker.env.items()
               if not k.startswith(("LIVE_", "DEMO_", "COMPOSE_"))}
    if live:
        settings = dict(
            line.split("=", 1)
            for line in path.read_text().splitlines()
            if "=" in line and not line.startswith("#")
        )
        wazuh = settings.get("LIVE_WAZUH") == "true"
        managed = settings.get("LIVE_MANAGED_WAZUH") == "true"
        if action == "start" and settings.get("LIVE_FEEDS") == "true":
            sys.exit("Live requires disabled public feeds. Set LIVE_FEEDS=false and use verified offline snapshots.")
        if args.offline and (settings.get("LIVE_FEEDS") == "true" or (wazuh and not managed)):
            sys.exit("Offline startup requires disabled public feeds and managed local Wazuh (or no Wazuh).")
        if managed:
            command.extend(["-f", str(ROOT / "deploy/local/managed-wazuh.yaml")])
        if (
            action == "start"
            and wazuh
            and not settings.get("LIVE_INDEXER", "").startswith("https://")
        ):
            sys.exit("Configure an HTTPS Wazuh indexer.")
        if action == "start" and wazuh:
            required = ["LIVE_READER", "LIVE_PASSWORD"]
            if settings.get("LIVE_MANAGER"):
                required.extend(["LIVE_MANAGER_USER", "LIVE_MANAGER_PASSWORD"])
            if not all(settings.get(name) for name in required):
                sys.exit("Missing Wazuh reader credentials in .env.aegis-live.local.")
        env["LIVE_INTERNAL"] = (
            "false" if (wazuh and not managed) else "true"
        )

    def run(parts, **kwargs):
        return subprocess.run(
            command + parts, cwd=ROOT, env=env, check=True, text=True, **kwargs
        )

    if action == "test":
        post_deploy(mode, run)
    elif action == "check-wazuh":
        # Use the running worker: it has the same network and CA as scheduled polls.
        run(["exec", "-T", "worker", "/app/apps/api/.venv/bin/python", "-m", "app.services.local_wazuh"])
    elif action == "reset":
        if not live:
            sys.exit("Use python3 start.py password for demo credentials.")
        account(run, reset=True)
    elif action == "start":
        if live:
            try:
                ensure_ca_directory(ROOT)
            except (OSError, CertificateConnectionError):
                sys.exit("Cannot create the local Live CA directory; check deploy/local/certs permissions.")
        if args.offline:
            verify_offline_config(mode, run, offline_docker, managed if live else False)
        build = ["--no-build", "--pull", "never"] if args.offline else ["--build"]
        if args.offline:
            print("Offline startup: using existing images without checking for updates.")
        run(["up", *build, "--wait", "--wait-timeout", "480"])
        if live:
            account(run)
        post_deploy(mode, run)
        if live:
            print("Open http://127.0.0.1:8788 and sign in with your local account.")
        else:
            print(
                "Open http://127.0.0.1:8787 and sign in as amara.okonkwo@aegisbridge.example"
            )
            print("Run start.py password to show the demo password.")
    else:
        run(
            {"stop": ["down"], "logs": ["logs", "--tail", "100"], "status": ["ps"]}[
                action
            ]
        )


if __name__ == "__main__":
    try:
        main()
    except FileNotFoundError:
        sys.exit("Install Docker with Compose v2 and start Docker first.")
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)

