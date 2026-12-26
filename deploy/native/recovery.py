"""Rotate a native Live recovery key and password without a network reset API."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

from deploy.native.demo import environment, executable, ROOT, workspace
from deploy.native.live import account_change, account_command, private_json, require_isolation


def reset(state, python, credential_file):
    if sys.platform != "linux" or os.geteuid() == 0:
        raise ValueError("Use the same unprivileged isolated Live guest")
    require_isolation()
    state = state.absolute()
    if state.is_symlink() or state.is_relative_to(ROOT) or not (state / "native-live.json").is_file():
        raise ValueError("Existing Live state required")
    if (ROOT / ".env").exists():
        raise ValueError("Refusing a source checkout with .env")
    python = executable(python)
    _, app = environment(state, workspace(state, "live"), "live")
    if account_command(python, app, ROOT, "status") != "ready":
        raise ValueError("Live administrator is unavailable")
    data = private_json(credential_file, ("email", "password", "key"))
    return account_change(python, app, ROOT, state, "reset", data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--credential-file", type=Path, required=True)
    args = parser.parse_args()
    try:
        path = reset(args.state, args.python, args.credential_file)
        print("Password reset completed. Secure the new recovery file: " + path.name)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        parser.exit(1, "Recovery failed. No recovery files were removed.\n")


if __name__ == "__main__":
    main()
