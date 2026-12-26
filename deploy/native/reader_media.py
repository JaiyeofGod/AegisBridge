"""Local-only restricted indexer reader envelope, never release media.

The owner transfers this private file independently of the application installer.
The same padded data format works on WSL stdin and a read-only macOS VM disk.
"""
import argparse
import base64
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import ssl
import stat
import sys

SIZE = 65536
UID = 10001
NAME = re.compile(r"aegis_native_[0-9a-f]{24}")
PRIVATE = tuple(ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def address(value):
    ip = ipaddress.IPv4Address(value)
    if ip == ipaddress.IPv4Address("127.0.0.1") or any(ip in net for net in PRIVATE):
        return str(ip)
    raise ValueError("Only an explicitly approved private IPv4 indexer is allowed")


def decode(raw):
    if len(raw) != SIZE:
        raise ValueError("Invalid reader media length")
    payload = raw.rstrip(b"\0")
    from deploy.native.media import unique_pairs
    obj = json.loads(payload, object_pairs_hook=unique_pairs)
    if set(obj) != {"reader", "ca"} or not isinstance(obj["reader"], dict):
        raise ValueError("Invalid reader envelope")
    reader = obj["reader"]
    if set(reader) != {"username", "password", "ca_sha256", "indexer_host"}:
        raise ValueError("Invalid reader identity")
    if (not all(isinstance(v, str) for v in reader.values())
            or not NAME.fullmatch(reader["username"])
            or not 16 <= len(reader["password"]) <= 1024
            or reader["indexer_host"] not in {"wazuh.indexer", "127.0.0.1"}):
        raise ValueError("Only a provisioned restricted reader is accepted")
    ca = base64.b64decode(obj["ca"], validate=True)
    if not 0 < len(ca) <= 32768 or hashlib.sha256(ca).hexdigest() != reader["ca_sha256"]:
        raise ValueError("Reader CA mismatch")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(cadata=ca.decode("ascii"))
    return reader, ca


def encode(reader, ca):
    raw = json.dumps({"reader": reader, "ca": base64.b64encode(ca).decode("ascii")},
                     separators=(",", ":")).encode()
    if len(raw) >= SIZE:
        raise ValueError("Reader media too large")
    raw = raw.ljust(SIZE, b"\0")
    decode(raw)
    return raw


def open_media(path):
    # Windows ACLs cannot be inferred from Unix mode bits. The input must be
    # on an owner-controlled filesystem, never a shared release or download.
    if path.resolve() != path.absolute() or path.is_symlink():
        raise ValueError("Canonical private reader media required")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != SIZE:
            raise ValueError("Invalid reader media")
        if os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise ValueError("Owner-only reader media required")
        raw = handle.read(SIZE + 1)
    decode(raw)
    return raw


def unpack(raw, directory):
    if os.geteuid() != 0 or directory.resolve() != directory.absolute():
        raise ValueError("Guest administrator and canonical directory required")
    data, ca = decode(raw)
    directory.mkdir(mode=0o711, exist_ok=False)
    directory.chmod(0o711)
    # The CA stays root-owned, while only the application service account
    # receives its own restricted reader credential.
    for name, payload, mode, uid in (
        ("reader.json", json.dumps(data).encode(), 0o600, UID),
        ("wazuh.pem", ca, 0o644, 0),
    ):
        fd = os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            os.fchown(stream.fileno(), uid, uid)
            os.fchmod(stream.fileno(), mode)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("pack", "stdin", "disk"))
    p.add_argument("destination", type=Path)
    p.add_argument("--reader", type=Path)
    p.add_argument("--ca", type=Path)
    args = p.parse_args()
    try:
        if args.action == "pack" and args.reader and args.ca:
            from deploy.native.live import private_json
            data = private_json(args.reader, ("username", "password", "ca_sha256", "indexer_host"))
            raw = encode(data, args.ca.read_bytes())
            fd = os.open(args.destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
        elif args.action == "stdin":
            unpack(sys.stdin.buffer.read(SIZE + 1), args.destination)
        elif args.action == "disk":
            if not stat.S_ISBLK(Path("/dev/vdb").stat().st_mode):
                raise ValueError("Expected read-only reader disk")
            with open("/dev/vdb", "rb") as stream:
                unpack(stream.read(SIZE + 1), args.destination)
        else:
            raise ValueError("Missing reader media inputs")
    except (OSError, ValueError, TypeError, KeyError):
        p.exit(1, "Private reader media rejected. No administrator credential was used.\n")


if __name__ == "__main__":
    main()
