"""Explicitly authorized, passive host LAN inventory. No probes or DNS lookups."""
import argparse
from datetime import UTC, datetime
import getpass
import http.cookiejar
import ipaddress
import json
import platform
import re
import socket
import subprocess
import sys
import time
from urllib.request import build_opener, HTTPCookieProcessor, HTTPRedirectHandler, ProxyHandler, Request

from deploy.local.passive_neighbors import PRIVATE, LABEL

MAC = re.compile(r"[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}")


def collect(interface, subnet, system=None, run=subprocess.run):
    net = ipaddress.ip_network(subnet, strict=True)
    if not LABEL.fullmatch(interface) or not any(net.version == n.version and net.subnet_of(n) for n in PRIVATE) or net.prefixlen < (16 if net.version == 4 else 64):
        raise ValueError("Select a named interface and limited private subnet")
    system = system or platform.system()
    if system == "Darwin":
        # Numeric IPv4 ARP cache, no reverse DNS lookups.
        if net.version != 4:
            raise ValueError("macOS passive discovery currently supports IPv4")
        cmd = ["/usr/sbin/arp", "-an"]
    elif system == "Windows":
        if not interface.isdecimal():
            raise ValueError("Use the numeric Windows interface index")
        cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
               "Get-NetNeighbor -InterfaceIndex " + interface +
               " | Select-Object IPAddress,LinkLayerAddress,State | ConvertTo-Json -Compress"]
    elif system == "Linux":
        cmd = ["ip", "-j", "neigh", "show", "dev", interface]
    else:
        raise ValueError("Unsupported host")
    raw = run(cmd, capture_output=True, text=True, check=True, timeout=15).stdout
    if len(raw) > 2_000_000:
        raise ValueError("Neighbor cache exceeds limit")
    if system == "Darwin":
        rows = []
        for line in raw.splitlines():
            match = re.search(r"\(([^)]+)\) at ([0-9a-fA-F:]+) on (\S+)", line)
            if match and match[3] == interface:
                mac = ":".join(part.zfill(2) for part in match[2].split(":"))
                rows.append((match[1], mac, "STALE"))
    else:
        source = json.loads(raw or "[]")
        if isinstance(source, dict):
            source = [source]
        if not isinstance(source, list) or len(source) > 1000:
            raise ValueError("Unexpected neighbor records")
        rows = []
        for row in source:
            if system == "Windows":
                state = str(row.get("State", "")).upper()
                # Get-NetNeighbor enum serialization may be numeric.
                state = {"2":"PROBE", "3":"DELAY", "4":"STALE", "5":"REACHABLE", "6":"PERMANENT"}.get(state, state)
                rows.append((row.get("IPAddress"), str(row.get("LinkLayerAddress", "")).replace("-", ":"), state))
            elif row.get("dev", interface) == interface:
                states = row.get("state", [])
                if isinstance(states, str):
                    states = [states]
                rows.extend((row.get("dst"), row.get("lladdr", ""), state) for state in states)
    now = datetime.now(UTC).isoformat()
    result = {}
    for address, mac, state in rows:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            continue
        if ip not in net or ip.is_multicast or ip.is_unspecified or ip == net.network_address or (net.version == 4 and ip == net.broadcast_address):
            continue
        if state not in {"REACHABLE", "STALE", "DELAY", "PROBE", "PERMANENT"} or not MAC.fullmatch(mac):
            continue
        mac = mac.lower()
        if mac == "00:00:00:00:00:00" or int(mac[:2], 16) & 1:
            continue
        result[str(ip)] = {"ip": str(ip), "mac_address": mac, "state": state, "timestamp": now}
    if len(result) > 1000:
        raise ValueError("Too many neighbors")
    return list(result.values())


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def publish(args):
    # Fixed, loopback-only Live API. No proxy or redirect; credentials stay
    # in this process and the local session, never on disk or in arguments.
    opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPCookieProcessor(http.cookiejar.CookieJar()))
    def call(path, body=None, csrf=None):
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if csrf:
            headers["X-CSRF-Token"] = csrf
        with opener.open(Request("http://127.0.0.1:8788/api/v1" + path,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers=headers), timeout=15) as response:
            return json.load(response)
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError("Live import requires a private local terminal")
    # Validate the scope before requesting credentials.
    collect(args.interface, args.subnet)
    login = call("/auth/login", {"email": input("Local administrator email: "), "password": getpass.getpass("Password: ")})
    csrf = login["csrf_token"]
    try:
        while True:
            rows = collect(args.interface, args.subnet)
            if rows:
                result = call("/local/network/import", {"source":"neighbors", "sensor":args.sensor,
                    "interface":args.interface, "subnet":args.subnet, "authorized":True,
                    "content":json.dumps(rows)}, csrf)
                print(f"Imported {result['added']} passive observations.", flush=True)
            else:
                print("No eligible cached neighbors; no devices marked disconnected.", flush=True)
            if not args.interval:
                break
            time.sleep(args.interval)
    finally:
        try:
            call("/auth/logout", {}, csrf)
        except OSError:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list-interfaces", action="store_true")
    parser.add_argument("--interface")
    parser.add_argument("--subnet")
    parser.add_argument("--sensor", default="local-host")
    parser.add_argument("--authorized", action="store_true")
    parser.add_argument("--import-live", action="store_true")
    parser.add_argument("--interval", type=int, default=0)
    args = parser.parse_args()
    if args.list_interfaces:
        for index, name in socket.if_nameindex():
            print(index, name)
        return
    if not args.authorized or not args.interface or not args.subnet or not LABEL.fullmatch(args.sensor):
        parser.error("Explicit authorization, interface and private subnet required")
    if args.interval and (not args.import_live or not 60 <= args.interval <= 3600):
        parser.error("Periodic import interval must be 60–3600 seconds")
    try:
        if args.import_live:
            publish(args)
        else:
            print(json.dumps(collect(args.interface, args.subnet)))
    except KeyboardInterrupt:
        print("Discovery stopped.")
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        parser.exit(1, "Discovery stopped; check local session, interface and approved subnet.\n")


if __name__ == "__main__":
    main()
