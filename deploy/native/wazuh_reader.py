"""Provision a new restricted Wazuh indexer identity in an offline Linux VM.

Uses strict TLS, a private administrator credential file and a unique role.
No existing role is overwritten, no administrator credential enters the app.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import stat

from deploy.native.live import private_json
from deploy.native.wazuh_install import require_vm

HOST = "wazuh.indexer"
PREFIX = "/_plugins/_security/api/"
INDEXES = ("wazuh-alerts*", "wazuh-monitoring-*", "wazuh-states-vulnerabilities*")
ROLE = {"cluster_permissions": ["cluster_composite_ops_ro"],
        "index_permissions": [{"index_patterns": list(INDEXES), "allowed_actions": ["read"]}],
        "tenant_permissions": []}


def request(context, identity, method, path, body=None, host=HOST):
    auth = base64.b64encode((identity["username"] + ":" + identity["password"]).encode()).decode()
    connection = http.client.HTTPSConnection(host, 9200, context=context, timeout=30)
    try:
        connection.request(method, path, body=None if body is None else json.dumps(body),
                           headers={"Authorization": "Basic " + auth, "Content-Type": "application/json"})
        response = connection.getresponse()
        raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("Unexpected indexer response size")
        return response.status, json.loads(raw) if raw else {}
    finally:
        connection.close()


def provision(admin_file, ca, output, host=HOST):
    require_vm()
    if host not in {HOST, "127.0.0.1"}:
        raise ValueError("Unexpected native indexer address")
    addresses = {v[4][0] for v in socket.getaddrinfo(host, 9200, type=socket.SOCK_STREAM)}
    if addresses != {"127.0.0.1"}:
        raise ValueError("Indexer must resolve exclusively to guest loopback")
    admin = private_json(admin_file, ("username", "password", "ca_sha256"))
    info = ca.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or ca.resolve() != ca.absolute():
        raise ValueError("Use the administrator-installed root CA")
    if hashlib.sha256(ca.read_bytes()).hexdigest() != admin["ca_sha256"]:
        raise ValueError("Wazuh CA digest mismatch")
    if output.exists() or output.is_symlink():
        raise ValueError("Choose a new private reader credential path")
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.load_verify_locations(str(ca))
    name = "aegis_native_" + secrets.token_hex(12)
    password = secrets.token_urlsafe(48) + "Aa1!"
    reader = {"username": name, "password": password, "ca_sha256": admin["ca_sha256"], "indexer_host": host}
    operations = (("roles/", ROLE), ("internalusers/", {"password": password, "backend_roles": []}),
                  ("rolesmapping/", {"users": [name], "backend_roles": [], "hosts": []}))
    for endpoint, body in operations:
        path = PREFIX + endpoint + name
        status, _ = request(tls, admin, "GET", path, host=host)
        if status != 404:
            raise ValueError("Refusing an existing or inaccessible indexer identity")
        status, _ = request(tls, admin, "PUT", path, body, host=host)
        if status not in {200, 201}:
            raise ValueError("Could not create the restricted indexer identity")
    status, auth = request(tls, reader, "GET", "/_plugins/_security/authinfo", host=host)
    if status != 200 or auth.get("user_name") != name or set(auth.get("roles", [])) != {name}:
        raise ValueError("Indexer returned unexpected reader permissions")
    # Do not issue a destructive write to verify denial. A security API read
    # must be denied, and each existing telemetry index must support search.
    status, _ = request(tls, reader, "GET", PREFIX + "internalusers", host=host)
    if status != 403:
        raise ValueError("Reader can access administrator API")
    for index in INDEXES:
        status, _ = request(tls, reader, "POST", "/" + index + "/_search", {"size": 0}, host=host)
        if status != 200:
            raise ValueError("Telemetry index is not readable; establish manager telemetry first")
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(reader, stream)
    print("Verified limited reader identity and three telemetry searches. Transfer the private credential to the guest app account.")


def install_reader_into_guest(root, reader_file, ca):
    """Transfer only the restricted reader and public CA into a verified rootfs."""
    require_vm()
    info = root.lstat()
    if root.resolve() != root.absolute() or not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
        raise ValueError("Use the private, imported Linux guest directory")
    data = private_json(reader_file, ("username", "password", "ca_sha256"), ("indexer_host",))
    if (data["username"].casefold() in {"admin", "kibanaserver", "wazuh", "wazuh-wui"}
            or data.get("indexer_host", HOST) not in {HOST, "127.0.0.1"}):
        raise ValueError("Only a restricted native reader may be transferred")
    info = ca.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError("Administrator-installed public CA required")
    raw = ca.read_bytes()
    if hashlib.sha256(raw).hexdigest() != data["ca_sha256"]:
        raise ValueError("CA digest mismatch")
    trust = root / "run/aegis-ca"
    home = root / "home/aegis-native"
    for path in (root / "run", root / "home", home):
        if path.resolve() != path or not path.is_dir():
            raise ValueError("Invalid guest directory")
    if home.stat().st_uid != 10001 or home.stat().st_mode & 0o022:
        raise ValueError("Unexpected guest account ownership")
    if (home / "wazuh-reader.json").exists() or (home / "wazuh-reader.json").is_symlink():
        raise ValueError("Existing reader configuration will not be replaced")
    trust.mkdir(mode=0o755, exist_ok=False)
    fd = os.open(trust / "wazuh.pem", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
    os.chmod(trust / "wazuh.pem", 0o644)
    home_fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open("wazuh-reader.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=home_fd)
        with os.fdopen(fd, "w") as stream:
            json.dump(data, stream)
            stream.flush()
            os.fchown(stream.fileno(), 10001, 10001)
    finally:
        os.close(home_fd)
    print("Restricted reader and public CA transferred to the isolated Linux guest.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--admin-file", type=Path, required=True)
    parser.add_argument("--ca", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--indexer-host", choices=(HOST, "127.0.0.1"), default=HOST)
    parser.add_argument("--guest-root", type=Path)
    parser.add_argument("--approved-dedicated-vm", action="store_true", required=True)
    args = parser.parse_args()
    try:
        provision(args.admin_file, args.ca, args.output, args.indexer_host)
        if args.guest_root is not None:
            install_reader_into_guest(args.guest_root, args.output, args.ca)
    except (OSError, ValueError, TypeError, KeyError, http.client.HTTPException, subprocess.SubprocessError):
        parser.exit(1, "Wazuh reader setup did not complete; inspect the local security configuration. No existing roles were overwritten.\n")


if __name__ == "__main__":
    main()
