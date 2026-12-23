"""Foreground, local-only passive sensor forwarding; no probes or router login."""
import argparse
from contextlib import contextmanager
from datetime import UTC, datetime
import getpass
import hashlib
import http.cookiejar
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
import urllib.request

from deploy.local import passive_router

MAX_BATCH = 2_000_000
MAX_LINES = 1000
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


@contextmanager
def regular(path):
    # Linux collector intentionally refuses links and nonregular input, including FIFOs.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("A regular source file is required.")
        yield stream, info


def anchor(stream, offset):
    stream.seek(max(0, offset - 4096))
    return digest(stream.read(min(4096, offset)))


def eve_batch(stream, info, cursor, start_at_end=False):
    identity = [info.st_dev, info.st_ino]
    if cursor:
        offset = cursor["offset"]
        if (cursor["identity"] != identity or type(offset) is not int or not 0 <= offset <= info.st_size
                or cursor["anchor"] != anchor(stream, offset)):
            raise ValueError("Sensor file rotated, truncated, or rewritten; checkpoint retained.")
    else:
        offset = 0
        if start_at_end:
            # Do not skip a partial record that could be completed later.
            offset = info.st_size
            if offset:
                stream.seek(offset - 1)
                if stream.read(1) != b"\n":
                    raise ValueError("Initial tail must end on a complete line.")
    if cursor is None and start_at_end:
        # Commit initial position before forwarding any newly appended records.
        return b"", {"identity": identity, "offset": offset, "anchor": anchor(stream, offset)}
    stream.seek(offset)
    lines = []
    size = 0
    for _ in range(MAX_LINES):
        room = MAX_BATCH - size
        if room <= 0:
            break
        raw = stream.readline(room + 1)
        if len(raw) > room:
            if not lines:
                raise ValueError("Sensor line exceeds batch size.")
            break
        if not raw.endswith(b"\n"):
            break
        lines.append(raw)
        size += len(raw)
    end = offset + size
    return b"".join(lines), {"identity": identity, "offset": end, "anchor": anchor(stream, end)}


def lease_batch(stream, info, cursor, net, now):
    raw = stream.read(MAX_BATCH + 1)
    if len(raw) > MAX_BATCH:
        raise ValueError("Lease snapshot exceeds limit.")
    after = os.fstat(stream.fileno())
    if (info.st_size, info.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("Lease snapshot changed during read.")
    mark = digest(raw)
    if cursor and cursor["digest"] == mark:
        return [], cursor
    stamp = datetime.fromtimestamp(info.st_mtime, UTC)
    # Use the snapshot time, not poll time; retries are idempotent.
    rows = passive_router.leases(raw.decode(), net, now)
    for row in rows:
        row["timestamp"] = stamp.isoformat()
    if len(rows) > MAX_LINES:
        raise ValueError("Lease snapshot exceeds record limit.")
    return rows, {"digest": mark}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Local API redirects are not permitted.")


class LocalSession:
    def __init__(self, port):
        if not 1 <= port <= 65535:
            raise ValueError("Invalid local port.")
        self.base = f"http://127.0.0.1:{port}/api/v1"
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
            NoRedirect(), urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf = None

    def request(self, path, body):
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        request = urllib.request.Request(self.base + path, json.dumps(body).encode(), headers, method="POST")
        with self.opener.open(request, timeout=30) as response:
            limit = 4_200_000 if path == "/local/detections/events/export" else 100_000
            raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("Unexpected local response.")
        return json.loads(raw)

    def login(self, email, password):
        result = self.request("/auth/login", {"email": email, "password": password})
        self.csrf = result["csrf_token"]
        if not isinstance(self.csrf, str) or not self.csrf or not list(self.jar):
            raise ValueError("Local session not established.")

    def send(self, body):
        result = self.request("/local/network/import", body)
        if (not isinstance(result, dict) or any(type(result.get(k)) is not int or result[k] < 0
                for k in ("added", "unique", "skipped")) or result["added"] > result["unique"]):
            raise ValueError("Unexpected acknowledgement; checkpoint retained.")
        return result

    def close(self):
        if self.csrf:
            try:
                self.request("/auth/logout", {})
            except Exception:
                pass
        self.jar.clear()
        self.csrf = None


@contextmanager
def locked_state(directory):
    import fcntl
    directory.mkdir(mode=0o700, parents=False, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError("Use a private owner-only state directory.")
    fd = os.open(directory / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "rb") as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise ValueError("Invalid state lock.")
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield directory / "checkpoint.json"


def load_state(path, binding):
    if not path.exists() and not path.is_symlink():
        return None
    with regular(path) as (stream, _):
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError("Invalid checkpoint.")
    state = json.loads(raw)
    if state.get("binding") != binding or not isinstance(state.get("cursor"), dict):
        raise ValueError("Checkpoint belongs to a different source or scope.")
    return state["cursor"]


def save_state(path, binding, cursor):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(json.dumps({"binding": binding, "cursor": cursor}, sort_keys=True).encode())
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            temporary.unlink(missing_ok=True)


def poll(source, kind, network, sensor, interface, path, binding, send, *, start_at_end=False, now=None):
    cursor = load_state(path, binding)
    with regular(source) as (stream, info):
        if kind == "suricata":
            raw, next_cursor = eve_batch(stream, info, cursor, start_at_end)
            rows = passive_router.eve(raw.decode(), network)
            content = "\n".join(json.dumps(row) for row in rows)
        else:
            rows, next_cursor = lease_batch(stream, info, cursor, network, now or datetime.now(UTC))
            content = json.dumps(rows)
    if rows:
        if len(rows) > MAX_LINES or len(content.encode()) > MAX_BATCH:
            raise ValueError("Filtered batch exceeds limit.")
        result = send({"source": kind, "sensor": sensor, "interface": interface, "subnet": str(network),
                       "authorized": True, "content": content})
    else:
        result = None
    # A failed or ambiguous request never advances the offset. Server-side
    # event identity makes replay safe for the same normalized records.
    if cursor != next_cursor:
        save_state(path, binding, next_cursor)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=["suricata", "dhcp"], required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--subnet", required=True)
    parser.add_argument("--sensor", required=True)
    parser.add_argument("--interface", required=True)
    parser.add_argument("--port", type=int, default=8788)
    parser.add_argument("--interval", type=int, default=30)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--start-at-end", action="store_true")
    parser.add_argument("--authorized", action="store_true")
    args = parser.parse_args()
    if (not args.authorized or not 5 <= args.interval <= 3600 or
            not LABEL.fullmatch(args.sensor) or not LABEL.fullmatch(args.interface)):
        parser.exit(1, "Explicit authorization, labels and interval 5–3600 seconds required.\n")
    session = None
    try:
        net = passive_router.subnet(args.subnet)
        if args.kind == "dhcp" and (net.version != 4 or args.start_at_end):
            raise ValueError("DHCP supports IPv4 snapshots only.")
        # Hash binding identifiers rather than persist paths or user information.
        binding = digest(json.dumps([str(args.source.absolute()), args.kind, str(net),
                                     args.sensor, args.interface, args.port]).encode())
        with locked_state(args.state) as path:
            load_state(path, binding)
            session = LocalSession(args.port)
            session.login(input("Local administrator email: "), getpass.getpass("Local password: "))
            while True:
                result = poll(args.source, args.kind, net, args.sensor, args.interface, path, binding,
                              session.send, start_at_end=args.start_at_end)
                if result is not None:
                    print(f"Accepted batch: added={result['added']}; unique={result['unique']}; skipped={result['skipped']}", flush=True)
                if args.once:
                    break
                time.sleep(args.interval)
    except KeyboardInterrupt:
        print("Stopped; accepted checkpoint retained.")
    except Exception:
        parser.exit(1, "Collector stopped; verify source, checkpoint, local session and API. No raw data logged.\n")
    finally:
        if session is not None:
            session.close()


if __name__ == "__main__":
    main()
