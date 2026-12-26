"""Isolated Live preview boundary. No host changes or privileged provisioning."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import socket
import ssl
import stat
import subprocess
from pathlib import Path

CA = Path("/run/aegis-ca/wazuh.pem")


def require_isolation(wazuh=False):
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise ValueError("Live preview requires a loopback-only network namespace")
    names = ("postgres", "valkey", "seaweedfs") + (("wazuh.indexer",) if wazuh else ())
    for name in names:
        addresses = {entry[4][0] for entry in socket.getaddrinfo(name, None, type=socket.SOCK_STREAM)}
        if addresses != {"127.0.0.1"}:
            raise ValueError("Unexpected private service resolution")


def private_json(path, fields, optional=()):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1 or info.st_size > 16384):
            raise ValueError("Use an owner-only regular credential file")
        obj = json.loads(handle.read(16385))
    if not isinstance(obj, dict) or not set(fields) <= set(obj) <= (set(fields) | set(optional)) or any(
            not isinstance(value, str) or not value.strip() for value in obj.values()):
        raise ValueError("Unexpected credential file format")
    return obj


def account_command(python, app, root, action, data=None):
    process = subprocess.run([python, "-m", "app.local_account", action],
        input=json.dumps(data or {}), text=True, capture_output=True,
        env=app, cwd=root, timeout=90, check=True)
    return process.stdout.strip()


def prompt_account():
    # Guest local serial/terminal only. Refuse redirected input and any
    # terminal where echo cannot be disabled; no credential temp file needed.
    import sys
    import termios
    if not sys.stdin.isatty():
        raise ValueError("Interactive administrator setup requires a local terminal")
    fd = sys.stdin.fileno()
    original = termios.tcgetattr(fd)
    data = {key: input(label + ": ").strip() for key, label in (
        ("email", "Email"), ("name", "Name"), ("organization", "Workspace"))}
    try:
        hidden = termios.tcgetattr(fd)
        hidden[3] &= ~termios.ECHO
        termios.tcsetattr(fd, termios.TCSAFLUSH, hidden)
        password = input("Administrator password: ")
        print()
        confirmation = input("Confirm password: ")
        print()
    finally:
        termios.tcsetattr(fd, termios.TCSAFLUSH, original)
    if not all(data.values()) or password != confirmation or not 12 <= len(password) <= 1024:
        raise ValueError("Invalid account values or password confirmation")
    return dict(data, password=password)


def initialize_account(python, app, root, state, account_file, interactive=False, host_recovery=False, recover=False):
    status = account_command(python, app, root, "status")
    if recover:
        if status != "ready" or not host_recovery:
            raise ValueError("Existing Live account and private host recovery required")
        data = prompt_recovery()
        path = account_change(python, app, root, state, "reset", data, host_recovery=True)
        print("Password reset completed. The new host recovery file is active.", flush=True)
        return
    if status == "ready":
        if account_file is not None or interactive:
            raise ValueError("An administrator already exists; omit account file on restart")
        return
    if status != "empty" or (account_file is None and not interactive) or (account_file is not None and interactive):
        raise ValueError("First Live launch requires an owner-only account file")
    data = prompt_account() if interactive else private_json(account_file, ("email", "name", "organization", "password"))
    path = account_change(python, app, root, state, "setup", data, host_recovery=host_recovery)
    print("Administrator initialized. The new host recovery file is active." if host_recovery
          else "Administrator initialized. Secure the recovery file: " + path.name, flush=True)


def prompt_recovery():
    import sys
    import termios
    if not sys.stdin.isatty():
        raise ValueError("Recovery requires the local terminal")
    email = input("Account email: ").strip()
    fd = sys.stdin.fileno()
    original = termios.tcgetattr(fd)
    try:
        hidden = termios.tcgetattr(fd)
        hidden[3] &= ~termios.ECHO
        termios.tcsetattr(fd, termios.TCSAFLUSH, hidden)
        key = input("Existing recovery key: ").strip()
        print()
        password = input("New password: ")
        print()
        confirm = input("Confirm password: ")
        print()
    finally:
        termios.tcsetattr(fd, termios.TCSAFLUSH, original)
    if not email or password != confirm or not 12 <= len(password) <= 1024 or len(key) != 64:
        raise ValueError("Invalid recovery input")
    return {"email": email, "password": password, "key": key}


def account_change(python, app, root, state, action, data, host_recovery=False):
    if action not in {"setup", "reset"}:
        raise ValueError("Unsupported account action")
    key = secrets.token_hex(32)
    path = state / ("recovery-" + secrets.token_hex(8) + ".txt")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(key + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    directory = os.open(state, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    # Leave the candidate file intact even if account creation fails.
    # The operator must verify success before treating it as active.
    if host_recovery:
        # Acknowledge an owner-only host copy before activating the candidate.
        from deploy.native.demo_credentials import deliver
        deliver(key)
    account_command(python, app, root, action, dict(data, new_key=key))
    return path


def wazuh_environment(path):
    data = private_json(path, ("username", "password", "ca_sha256"), ("indexer_host",))
    host = data.get("indexer_host", "wazuh.indexer")
    if host not in {"wazuh.indexer", "127.0.0.1"}:
        raise ValueError("Unexpected native indexer address")
    if data["username"].casefold() in {"admin", "kibanaserver", "wazuh", "wazuh-wui"}:
        raise ValueError("Use a dedicated read-only indexer identity")
    for parent in (CA.parent, CA.parent.parent):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError("Wazuh trust directory must be root-owned")
    info = CA.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError("Wazuh CA must be installed by the guest administrator")
    if hashlib.sha256(CA.read_bytes()).hexdigest() != data["ca_sha256"]:
        raise ValueError("Wazuh CA pin mismatch")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(str(CA))
    with socket.create_connection((host, 9200), timeout=10) as connection:
        with context.wrap_socket(connection, server_hostname=host):
            pass
    if data["username"].startswith("aegis_native_"):
        from deploy.native.wazuh_reader import verify_reader
        verify_reader(context, data, host)
    return dict(WAZUH_ENABLED="true", WAZUH_VERIFY_TLS="true",
        WAZUH_INDEXER_URL=f"https://{host}:9200", WAZUH_USERNAME=data["username"],
        WAZUH_PASSWORD=data["password"], LOCAL_MONITORING="true", LOCAL_FINDINGS="true")
