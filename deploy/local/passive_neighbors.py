"""Export the existing Linux neighbor cache for an explicitly approved private LAN.

No ping, scan, packet capture, router changes, or network transmission.
"""
import argparse
from datetime import UTC, datetime
import ipaddress
import json
import re
import subprocess

LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
PRIVATE = tuple(ipaddress.ip_network(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))


def collect(interface, subnet, *, run=subprocess.run):
    if not LABEL.fullmatch(interface):
        raise ValueError("Invalid interface.")
    network = ipaddress.ip_network(subnet, strict=True)
    if (not any(network.version == item.version and network.subnet_of(item) for item in PRIVATE)
            or network.prefixlen < (16 if network.version == 4 else 64)):
        raise ValueError("Select a limited private subnet.")
    result = run(["ip", "-j", "neigh", "show", "dev", interface],
                 capture_output=True, text=True, check=True, timeout=10)
    if len(result.stdout) > 2_000_000:
        raise ValueError("Neighbor table is too large.")
    rows = json.loads(result.stdout)
    if not isinstance(rows, list) or len(rows) > 1000:
        raise ValueError("Unexpected neighbor table size.")
    now = datetime.now(UTC).isoformat()
    output = []
    for row in rows:
        address = ipaddress.ip_address(row["dst"])
        states = row.get("state", [])
        if isinstance(states, str):
            states = [states]
        state = next((x for x in states if x in {"REACHABLE", "STALE", "DELAY", "PROBE", "PERMANENT"}), None)
        if address in network and state and row.get("dev", interface) == interface:
            output.append({"ip": str(address), "state": state, "timestamp": now})
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", required=True)
    parser.add_argument("--subnet", required=True)
    parser.add_argument("--authorized", action="store_true")
    args = parser.parse_args()
    if not args.authorized:
        parser.exit(1, "Explicit LAN authorization required.\n")
    try:
        print(json.dumps(collect(args.interface, args.subnet)))
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        parser.exit(1, "Passive neighbor export failed. Check the selected Linux interface and subnet.\n")


if __name__ == "__main__":
    main()
