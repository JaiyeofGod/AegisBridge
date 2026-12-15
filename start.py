"""Manage an isolated local AegisBridge demo with Docker Compose."""
import argparse
import os
from pathlib import Path
import secrets
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "deploy/local/compose.yaml"
ENV = ROOT / ".env.aegis-demo.local"
KEYS = ("DEMO_ADMIN", "DEMO_DB", "DEMO_SESSION", "DEMO_STORAGE")


def initialize(path):
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    with os.fdopen(fd, "w", encoding="ascii") as file:
        for key in KEYS:
            print(f"{key}={secrets.token_hex(32)}", file=file)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", default="start",
                        choices=["start", "stop", "logs", "status", "password"])
    action = parser.parse_args().action
    if action == "start":
        initialize(ENV)
    if not ENV.is_file():
        sys.exit("Missing demo credentials. Start the demo first or restore the credentials file.")
    if action == "password":
        for line in ENV.read_text(encoding="ascii").splitlines():
            if line.startswith("DEMO_ADMIN="):
                print(line.split("=", 1)[1])
                return
        sys.exit("No demo password found.")
    command = ["docker", "compose", "--project-name", "aegisbridge-demo",
               "--env-file", str(ENV), "-f", str(CONFIG)]
    options = {"start": ["up", "--build", "--wait", "--wait-timeout", "480"],
               "stop": ["down"], "logs": ["logs", "--tail", "100"], "status": ["ps"]}
    env = {k: v for k, v in os.environ.items() if k not in KEYS and not k.startswith("COMPOSE_")}
    try:
        subprocess.run(command + options[action], cwd=ROOT, env=env, check=True)
    except FileNotFoundError:
        sys.exit("Install Docker with Compose v2 and start Docker first.")
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    if action == "start":
        print("Open http://127.0.0.1:8787 and sign in as amara.okonkwo@aegisbridge.example")
        print("Run start.py with the password argument to display the local password.")


if __name__ == "__main__":
    main()
