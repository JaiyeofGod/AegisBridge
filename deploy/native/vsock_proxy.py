"""Fixed-port host-to-guest Demo/Live UI bridge. No NIC, proxy targets or WAN."""
import socket
import threading
from selectors import DefaultSelector, EVENT_READ

PORT = 8787
MAX_CONNECTIONS = 24


def relay(left, right):
    # Socket pairs are fully bounded; no application credentials are logged.
    with left, right, DefaultSelector() as selector:
        for source, dest in ((left, right), (right, left)):
            source.settimeout(30)
            selector.register(source, EVENT_READ, dest)
        while selector.get_map():
            events = selector.select(timeout=120)
            if not events:
                return
            for key, _ in events:
                source, dest = key.fileobj, key.data
                try:
                    data = source.recv(65536)
                    if data:
                        dest.sendall(data)
                    else:
                        selector.unregister(source)
                        try:
                            dest.shutdown(socket.SHUT_WR)
                        except OSError:
                            pass
                except OSError:
                    return


def serve(port=PORT):
    if port not in (8787, 8788):
        raise ValueError("Unsupported UI port")
    limit = threading.BoundedSemaphore(MAX_CONNECTIONS)
    with socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM) as server:
        server.bind((socket.VMADDR_CID_ANY, port))
        server.listen(MAX_CONNECTIONS)
        while True:
            client, peer = server.accept()
            if peer[0] != socket.VMADDR_CID_HOST or not limit.acquire(blocking=False):
                client.close()
                continue
            def handle(conn):
                try:
                    with conn:
                        with socket.create_connection(("127.0.0.1", port), timeout=5) as upstream:
                            relay(conn, upstream)
                except OSError:
                    pass
                finally:
                    limit.release()
            threading.Thread(target=handle, args=(client,), daemon=True).start()


def indexer():
    """Guest loopback 9200 to fixed host virtio port 9200, TLS stays end-to-end."""
    from deploy.native.namespace_bridge import serve as bridge
    bridge((socket.AF_INET, ("127.0.0.1", 9200)),
           (socket.AF_VSOCK, (socket.VMADDR_CID_HOST, 9200)))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("demo", "live", "indexer"), default="demo", nargs="?")
    mode = parser.parse_args().mode
    indexer() if mode == "indexer" else serve(8788 if mode == "live" else PORT)
