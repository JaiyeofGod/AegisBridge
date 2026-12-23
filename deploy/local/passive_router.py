"""Read an authorized dnsmasq IPv4 lease snapshot, or sanitize Suricata EVE metadata.
No router login, active probe, packet capture, or network transmission.
"""
import argparse
from datetime import UTC, datetime
import ipaddress
import json
from pathlib import Path

from deploy.local.passive_neighbors import PRIVATE


def subnet(value):
    net = ipaddress.ip_network(value, strict=True)
    if not any(net.version == n.version and net.subnet_of(n) for n in PRIVATE) or net.prefixlen < (16 if net.version == 4 else 64):
        raise ValueError("Limited private subnet required.")
    return net


def leases(raw, net, now):
    result = {}
    for line in raw.splitlines():
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) != 5:
            raise ValueError("Expected IPv4 dnsmasq lease records.")
        expiry, _, address, _, _ = parts
        address = ipaddress.IPv4Address(address)
        expiry = int(expiry)
        if expiry < 0:
            raise ValueError("Invalid lease expiry.")
        if address not in net or (expiry and expiry <= now.timestamp()):
            continue
        result[str(address)] = {"ip": str(address), "state": "STALE", "timestamp": now.isoformat()}
    return list(result.values())


def eve(raw, net):
    result = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("event_type") not in {"alert", "flow", "dns"}:
            continue
        a, b = ipaddress.ip_address(row["src_ip"]), ipaddress.ip_address(row["dest_ip"])
        if a not in net and b not in net:
            continue
        # Keep the source/destination direction but redact public or out-of-scope peers.
        clean = {key: row[key] for key in ("timestamp", "event_type")}
        clean.update(src_ip=str(a) if a in net else "0.0.0.0", dest_ip=str(b) if b in net else "0.0.0.0")
        if row.get("proto") in {"TCP", "UDP", "ICMP", "ICMPV6", "SCTP", "ESP"}:
            clean["proto"] = row["proto"]
        if row["event_type"] == "alert":
            clean["alert"] = {k: row["alert"][k] for k in ("signature_id", "severity")}
        elif row["event_type"] == "flow":
            clean["flow"] = {k: row["flow"][k] for k in ("pkts_toserver", "pkts_toclient", "bytes_toserver", "bytes_toclient")}
        elif row.get("dns", {}).get("rcode") in {"NOERROR", "NXDOMAIN", "SERVFAIL", "REFUSED"}:
            clean["dns"] = {"rcode": row["dns"]["rcode"]}
        if "flow_id" in row:
            clean["flow_id"] = row["flow_id"]
        result.append(clean)
    return result


def export(kind, source, network, output, now):
    if source.is_symlink() or not source.is_file() or source.stat().st_size > 2_000_000:
        raise ValueError("Choose a regular bounded local export.")
    with source.open("rb") as stream:
        raw = stream.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("Input exceeds limit.")
    raw = raw.decode()
    net = subnet(network)
    if kind == "dhcp":
        rows = leases(raw, net, now)
        result = json.dumps(rows)
    elif kind == "suricata":
        rows = eve(raw, net)
        result = "\n".join(json.dumps(row) for row in rows)
    else:
        raise ValueError("Unsupported source.")
    if not 1 <= len(rows) <= 1000 or len(result.encode()) > 2_000_000:
        raise ValueError("Expected 1–1000 in-scope records.")
    with output.open("x", encoding="utf-8") as stream:
        stream.write(result)
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=["dhcp", "suricata"], required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--subnet", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--authorized", action="store_true")
    args = parser.parse_args()
    if not args.authorized:
        parser.exit(1, "Explicit network authorization required.\n")
    try:
        print("Selected observations:", export(args.kind, args.source, args.subnet, args.output, datetime.now(UTC)))
    except (ValueError, TypeError, KeyError, OSError, OverflowError):
        parser.exit(1, "Passive export failed; no verified report produced.\n")


if __name__ == "__main__":
    main()
