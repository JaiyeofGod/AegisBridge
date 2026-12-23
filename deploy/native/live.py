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


def private_json(path, fields):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1 or info.st_size > 16384):
            raise ValueError("Use an owner-only regular credential file")
        obj = json.loads(handle.read(16385))
    if not isinstance(obj, dict) or set(obj) != set(fields) or any(
            not isinstance(value, str) or not value.strip() for value in obj.values()):
        raise ValueError("Unexpected credential file format")
    return obj


def account_command(python, app, root, action, data=None):
    process = subprocess.run([python, "-m", "app.local_account", action],
        input=json.dumps(data or {}), text=True, capture_output=True,
        env=app, cwd=root, timeout=90, check=True)
    return process.stdout.strip()


def initialize_account(python, app, root, state, account_file):
    status = account_command(python, app, root, "status")
    if status == "ready":
        if account_file is not None:
            raise ValueError("An administrator already exists; omit account file on restart")
        return
    if status != "empty" or account_file is None:
        raise ValueError("First Live launch requires an owner-only account file")
    data = private_json(account_file, ("email", "name", "organization", "password"))
    path = account_change(python, app, root, state, "setup", data)
    print("Administrator initialized. Secure the recovery file: " + path.name, flush=True)


def account_change(python, app, root, state, action, data):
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
    account_command(python, app, root, action, dict(data, new_key=key))
    return path


def wazuh_environment(path):
    data = private_json(path, ("username", "password", "ca_sha256"))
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
    with socket.create_connection(("wazuh.indexer", 9200), timeout=10) as connection:
        with context.wrap_socket(connection, server_hostname="wazuh.indexer"):
            pass
    return dict(WAZUH_ENABLED="true", WAZUH_VERIFY_TLS="true",
        WAZUH_INDEXER_URL="https://wazuh.indexer:9200", WAZUH_USERNAME=data["username"],
        WAZUH_PASSWORD=data["password"], LOCAL_MONITORING="true", LOCAL_FINDINGS="true")
