"""Fixed endpoint relay between network namespaces; no arbitrary proxy target.

Only four reviewed directions exist. UNIX sockets are filesystem-local and
created in a fresh, private administrator-controlled runtime directory.
"""
from __future__ import annotations

import argparse
import ipaddress
import os
from pathlib import Path
import socket
import threading

from deploy.native.vsock_proxy import relay, MAX_CONNECTIONS

LIVE_PORT = 8788
AGENT_PORT = 1514


def endpoints(mode, directory, address=None):
    if not hasattr(socket, "AF_UNIX"):
        raise ValueError("Namespace bridge requires Unix sockets in the Linux guest")
    directory = Path(directory)
    if not directory.is_absolute() or directory.resolve() != directory:
        raise ValueError("Canonical bridge directory required")
    if mode == "ui-outside":
        return (socket.AF_INET, ("127.0.0.1", LIVE_PORT)), (socket.AF_UNIX, str(directory / "ui" / "socket"))
    if mode == "ui-inside":
        return (socket.AF_UNIX, str(directory / "ui" / "socket")), (socket.AF_INET, ("127.0.0.1", LIVE_PORT))
    if mode == "agent-outside":
        return (socket.AF_UNIX, str(directory / "agent.sock")), (socket.AF_INET, ("127.0.0.1", AGENT_PORT))
    if mode == "agent-inside" and address:
        ip = ipaddress.IPv4Address(address)
        if not any(ip in ipaddress.IPv4Network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
            raise ValueError("Only RFC1918 agent endpoints are allowed")
        return (socket.AF_INET, (str(ip), AGENT_PORT)), (socket.AF_UNIX, str(directory / "agent.sock"))
    if mode == "indexer-outside" and address:
        from deploy.native.reader_media import address as approved
        return (socket.AF_UNIX, str(directory / "indexer.sock")), (socket.AF_INET, (approved(address), 9200))
    if mode == "indexer-inside" and address is None:
        return (socket.AF_INET, ("127.0.0.1", 9200)), (socket.AF_UNIX, str(directory / "indexer.sock"))
    if mode == "indexer-lan" and address:
        from deploy.native.reader_media import address as approved
        bind = approved(address)
        if bind == "127.0.0.1":
            raise ValueError("LAN listener must be on the dedicated adapter")
        return (socket.AF_INET, (bind, 9200)), (socket.AF_UNIX, str(directory / "indexer.sock"))
    raise ValueError("Unsupported bridge mode")


def serve(listener, upstream):
    # Do not unlink an existing socket: an occupied address is a hard error.
    limit = threading.BoundedSemaphore(MAX_CONNECTIONS)
    with socket.socket(listener[0], socket.SOCK_STREAM) as server:
        if listener[0] == socket.AF_INET:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(listener[1])
        if listener[0] == socket.AF_UNIX:
            os.chmod(listener[1], 0o600)
            if Path(listener[1]).name == "indexer.sock":
                os.chown(listener[1], 10001, 10001)
        server.listen(MAX_CONNECTIONS)
        while True:
            client, _ = server.accept()
            if not limit.acquire(blocking=False):
                client.close()
                continue

            def handle(conn):
                try:
                    with conn, socket.socket(upstream[0], socket.SOCK_STREAM) as target:
                        target.settimeout(5)
                        target.connect(upstream[1])
                        relay(conn, target)
                except OSError:
                    pass
                finally:
                    limit.release()

            threading.Thread(target=handle, args=(client,), daemon=True).start()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("ui-outside", "ui-inside", "agent-outside", "agent-inside", "indexer-outside", "indexer-inside", "indexer-lan"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--address")
    args = parser.parse_args()
    try:
        serve(*endpoints(args.mode, args.directory, args.address))
    except (OSError, ValueError):
        parser.exit(1, "Fixed namespace bridge unavailable.\n")


if __name__ == "__main__":
    main()
