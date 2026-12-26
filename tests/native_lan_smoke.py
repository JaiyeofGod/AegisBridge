"""Disposable Linux network-namespace acceptance; synthetic manager bytes only."""
import os
from pathlib import Path
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time

from deploy.native import wazuh_lan


class Echo(socketserver.BaseRequestHandler):
    def handle(self):
        data = self.request.recv(4096)
        if data:
            self.request.sendall(data)


def run(*args):
    return subprocess.run(args, check=True, timeout=30, capture_output=True, text=True)


def main():
    if os.geteuid() != 0 or {x[1] for x in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("Test requires a disposable network namespace")
    ip = wazuh_lan.IP
    run(ip, "link", "set", "lo", "up")
    manager = socketserver.ThreadingTCPServer(("127.0.0.1", 1514), Echo)
    manager.daemon_threads = True
    thread = threading.Thread(target=manager.serve_forever, daemon=True)
    thread.start()
    run(ip, "netns", "add", "aegis-ci-endpoint")
    process = None
    try:
        run(ip, "link", "add", "agent0", "type", "veth", "peer", "name", "client0")
        run(ip, "link", "set", "client0", "netns", "aegis-ci-endpoint")
        run(ip, "-n", "aegis-ci-endpoint", "addr", "add", "192.168.245.20/24", "dev", "client0")
        run(ip, "-n", "aegis-ci-endpoint", "link", "set", "client0", "up")
        # Call the actual runtime, bypassing only the physical systemd-VM
        # approval prerequisite in this disposable CI namespace.
        process = subprocess.Popen([sys.executable, "-c",
            "import signal; from deploy.native.wazuh_lan import run_lane;"
            "signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()));"
            "\ntry: run_lane('agent0','192.168.245.0/24','192.168.245.10')\nexcept KeyboardInterrupt: pass"],
            cwd=Path.cwd())
        for _ in range(50):
            if process.poll() is not None:
                raise RuntimeError("LAN relay exited")
            if {x[1] for x in socket.if_nameindex()} == {"lo"}:
                break
            time.sleep(0.2)
        else:
            raise RuntimeError("Adapter did not move out of manager namespace")
        client = """
import socket,time
for _ in range(30):
    try:
        with socket.create_connection(('192.168.245.10',1514),timeout=1) as conn:
            conn.sendall(b'authorized-lab-fixture')
            assert conn.recv(4096)==b'authorized-lab-fixture'
        break
    except OSError:
        time.sleep(.2)
else:
    raise SystemExit('Agent relay did not become ready')
for port in (1515,443,9200,55000,8788):
    try:
        conn=socket.create_connection(('192.168.245.10',port),timeout=.4)
    except OSError:
        continue
    conn.close()
    raise SystemExit('Unexpected LAN service')
"""
        run(ip, "netns", "exec", "aegis-ci-endpoint", sys.executable, "-c", client)
        assert {x[1] for x in socket.if_nameindex()} == {"lo"}
        print("PASS isolated Wazuh agent relay and denied alternate ports")
    finally:
        if process is not None and process.poll() is None:
            process.send_signal(signal.SIGTERM)
            process.wait(timeout=30)
        manager.shutdown()
        manager.server_close()
        try:
            # Verify return before deleting the peer (which destroys the veth).
            import json
            assert "agent0" in {x[1] for x in socket.if_nameindex()}
            link = json.loads(run(ip, "-j", "addr", "show", "dev", "agent0").stdout)[0]
            assert "UP" not in link["flags"] and not link["addr_info"]
        finally:
            run(ip, "netns", "del", "aegis-ci-endpoint")
    print("PASS relay shutdown and retained disconnected boundary")


if __name__ == "__main__":
    main()
