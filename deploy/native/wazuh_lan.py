"""Expose only the Wazuh agent transport on an explicitly authorized lab LAN.

Move one DOWN, unconfigured dedicated adapter into a temporary network
namespace. The manager/indexer/application keep their original loopback-only
namespace. No enrollment, dashboard, API, route, NAT or WAN exposure. Indexer TLS is
closed by default; an explicit single-client exception is available.
Only pre-enrolled agents using their own Wazuh authentication keys are accepted.
Run from the local console of a dedicated Linux VM, never an SSH session.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time

IP = "/usr/sbin/ip"
NFT = "/usr/sbin/nft"
PRIVATE = tuple(ipaddress.IPv4Network(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
ROOT = Path(__file__).resolve().parents[2]


def config(interface, cidr, address):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,14}", interface) or interface == "lo":
        raise ValueError("Specify one dedicated LAN adapter")
    network = ipaddress.IPv4Network(cidr, strict=True)
    ip = ipaddress.IPv4Address(address)
    if not 16 <= network.prefixlen <= 30 or not any(network.subnet_of(x) for x in PRIVATE):
        raise ValueError("Use a bounded RFC1918 network")
    if ip not in network or ip in (network.network_address, network.broadcast_address):
        raise ValueError("Manager address must be a usable address on the approved LAN")
    return str(network), str(ip), network.prefixlen


def rules(interface, network, address, reader_client=None):
    cidr, ip, _ = config(interface, network, address)
    reader_in = reader_out = ""
    if reader_client is not None:
        client = ipaddress.IPv4Address(reader_client)
        subnet = ipaddress.IPv4Network(cidr)
        if client not in subnet or client in (subnet.network_address, subnet.broadcast_address, ipaddress.IPv4Address(ip)):
            raise ValueError("Reader client must be a distinct approved LAN IPv4 address")
        reader_in = f'iifname "{interface}" ip saddr {client} ip daddr {ip} tcp dport 9200 ct state new,established accept'
        reader_out = f'oifname "{interface}" ip saddr {ip} ip daddr {client} tcp sport 9200 ct state established accept'
    # The separate namespace has no default route. nftables additionally
    # rejects every unsolicited input, every new outbound flow and forwarding.
    return f"""table inet aegis_agent {{
 chain incoming {{
  type filter hook input priority 0; policy drop;
  iifname "lo" accept
  ct state invalid drop
  iifname "{interface}" ip saddr {cidr} ip daddr {ip} tcp dport 1514 ct state new,established accept
  {reader_in}
 }}
 chain outgoing {{
  type filter hook output priority 0; policy drop;
  oifname "lo" accept
  oifname "{interface}" ip saddr {ip} ip daddr {cidr} tcp sport 1514 ct state established accept
  {reader_out}
 }}
 chain transit {{
  type filter hook forward priority 0; policy drop;
 }}
}}
"""


def command(*args, capture=False, data=None, check=True):
    return subprocess.run(args, input=data, text=True, check=check, timeout=30,
                          stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                          stderr=subprocess.PIPE if capture else None)


def preflight(interface):
    if {name for _, name in socket.if_nameindex()} != {"lo", interface}:
        raise ValueError("Disconnect every other interface before enabling the lab LAN")
    link = json.loads(command(IP, "-j", "addr", "show", "dev", interface, capture=True).stdout)
    if len(link) != 1 or "UP" in link[0]["flags"] or link[0].get("addr_info"):
        raise ValueError("The dedicated adapter must be DOWN with no configured addresses")
    for family in ("-4", "-6"):
        if command(IP, family, "route", "show", "default", capture=True).stdout.strip():
            raise ValueError("No default routes are allowed")
    with socket.create_connection(("127.0.0.1", 1514), timeout=5):
        pass


def require_dedicated_vm():
    if sys.platform != "linux" or os.geteuid() != 0 or not Path("/run/systemd/system").is_dir():
        raise ValueError("Dedicated systemd Linux VM administrator required")
    if subprocess.run(["/usr/bin/systemd-detect-virt", "--vm", "--quiet"]).returncode:
        raise ValueError("Refusing host installation")
    command("/usr/bin/systemctl", "is-active", "--quiet", "wazuh-manager")


def run_lane(interface, network, address, reader_client=None):
    cidr, ip, prefix = config(interface, network, address)
    preflight(interface)
    policy = rules(interface, cidr, ip, reader_client)
    if reader_client is not None:
        with socket.create_connection(("127.0.0.1", 9200), timeout=5):
            pass
    namespace = "aegis-agent-" + secrets.token_hex(6)
    directory = Path(tempfile.mkdtemp(prefix="aegis-agent-", dir="/run"))
    outer = inner = reader_outer = reader_inner = None
    created = moved = False
    def launch(*args):
        return subprocess.Popen(args, cwd=ROOT, stdin=subprocess.DEVNULL,
                                env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"})
    try:
        command(IP, "netns", "add", namespace)
        created = True
        command(IP, "link", "set", "dev", interface, "netns", namespace)
        moved = True
        if {name for _, name in socket.if_nameindex()} != {"lo"}:
            raise ValueError("Manager namespace lost its isolation boundary")
        # Apply filter BEFORE enabling the interface. nft validates atomically,
        # and no host firewall rule or existing system configuration is changed.
        command(IP, "netns", "exec", namespace, NFT, "-f", "-", data=policy)
        command(IP, "-n", namespace, "addr", "add", f"{ip}/{prefix}", "dev", interface)
        command(IP, "-n", namespace, "link", "set", "lo", "up")
        outer = launch(sys.executable, "-m", "deploy.native.namespace_bridge", "agent-outside", str(directory))
        for _ in range(50):
            if (directory / "agent.sock").exists():
                break
            if outer.poll() is not None:
                raise ValueError("Manager bridge failed to start")
            time.sleep(0.1)
        else:
            raise ValueError("Manager bridge did not become ready")
        command(IP, "-n", namespace, "link", "set", "dev", interface, "up")
        for family in ("-4", "-6"):
            if command(IP, "-n", namespace, family, "route", "show", "default", capture=True).stdout.strip():
                raise ValueError("Unexpected default route")
        inner = launch(IP, "netns", "exec", namespace, sys.executable, "-m",
                       "deploy.native.namespace_bridge", "agent-inside", str(directory), "--address", ip)
        time.sleep(0.3)
        if inner.poll() is not None:
            raise ValueError("LAN relay failed to bind")
        if reader_client is not None:
            reader_outer = launch(sys.executable, "-m", "deploy.native.namespace_bridge", "indexer-outside",
                                  str(directory), "--address", "127.0.0.1")
            for _ in range(50):
                if (directory / "indexer.sock").exists():
                    break
                if reader_outer.poll() is not None:
                    raise ValueError("Indexer relay failed")
                time.sleep(0.1)
            else:
                raise ValueError("Indexer relay did not become ready")
            reader_inner = launch(IP, "netns", "exec", namespace, sys.executable, "-m",
                                  "deploy.native.namespace_bridge", "indexer-lan", str(directory), "--address", ip)
            time.sleep(0.3)
            if reader_inner.poll() is not None:
                raise ValueError("Indexer LAN relay failed")
            print("Explicit single-client TLS indexer lane enabled; Wazuh authentication still required.", flush=True)
        print(f"Authorized agent transport ready: {ip}:1514 ({cidr}). No enrollment service exposed.", flush=True)
        while all(p is None or p.poll() is None for p in (outer, inner, reader_outer, reader_inner)):
            time.sleep(0.5)
        raise ValueError("A relay unexpectedly stopped")
    finally:
        # On all normal exit paths, first bring the private adapter DOWN.
        # If an operation fails, leave the namespace isolated, never return
        # an enabled or configured adapter to the original namespace.
        if moved:
            command(IP, "-n", namespace, "link", "set", "dev", interface, "down", check=False)
        for process in (reader_inner, reader_outer, inner, outer):
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        restored = not moved
        if moved:
            down = command(IP, "-n", namespace, "link", "set", "dev", interface, "down", check=False)
            flush = command(IP, "-n", namespace, "addr", "flush", "dev", interface, check=False)
            if down.returncode == flush.returncode == 0:
                restored = command(IP, "-n", namespace, "link", "set", "dev", interface,
                                   "netns", str(os.getpid()), check=False).returncode == 0
        if created and restored:
            command(IP, "netns", "del", namespace, check=False)
        elif created:
            print("Adapter remains in its isolated namespace; use the local console to inspect it.", file=sys.stderr)
        (directory / "agent.sock").unlink(missing_ok=True)
        (directory / "indexer.sock").unlink(missing_ok=True)
        directory.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", required=True)
    parser.add_argument("--network", required=True)
    parser.add_argument("--address", required=True)
    parser.add_argument("--reader-client", help="Explicitly approve exactly one source IPv4 for indexer TLS 9200; default is disabled")
    parser.add_argument("--approved-dedicated-vm", action="store_true", required=True)
    args = parser.parse_args()
    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    try:
        require_dedicated_vm()
        run_lane(args.interface, args.network, args.address, args.reader_client)
    except KeyboardInterrupt:
        print("Agent transport stopped.")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        parser.exit(1, "Agent transport failed. Inspect the local VM console; no existing records removed.\n")


if __name__ == "__main__":
    main()
