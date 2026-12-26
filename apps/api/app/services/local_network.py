"""Bounded passive metadata intake. No packet capture, probes, or router changes."""
from datetime import UTC, datetime, timedelta
import hashlib
import ipaddress
import json
import re


RETENTION = timedelta(days=30)
PRIVATE = tuple(ipaddress.ip_network(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
PROTOCOLS = {"TCP", "UDP", "ICMP", "ICMPV6", "SCTP", "ESP"}


def scope(value):
    net = ipaddress.ip_network(value, strict=True)
    if not any(net.version == allowed.version and net.subnet_of(allowed) for allowed in PRIVATE):
        raise ValueError("Only an explicitly approved private LAN is supported.")
    if net.prefixlen < (16 if net.version == 4 else 64):
        raise ValueError("Choose a single limited private subnet.")
    return net


def timestamp(value, now):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("Missing timestamp.")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None or not now - RETENTION <= stamp <= now + timedelta(minutes=5):
        raise ValueError("Timestamp outside the supported retention window.")
    return stamp.astimezone(UTC)


def bounded_int(value, max_value=2**53 - 1):
    if type(value) is not int or not 0 <= value <= max_value:
        raise ValueError("Invalid numeric metadata.")
    return value


def parse(source, sensor, interface, subnet, content, now):
    net = scope(subnet)
    if not LABEL.fullmatch(sensor) or not LABEL.fullmatch(interface):
        raise ValueError("Invalid sensor or interface label.")
    if len(content.encode("utf-8")) > 2_000_000:
        raise ValueError("Report exceeds the metadata limit.")
    if source in {"neighbors", "dhcp"}:
        rows = json.loads(content)
    elif source == "suricata":
        rows = [json.loads(line) for line in content.splitlines() if line.strip()]
    else:
        raise ValueError("Unsupported passive source.")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 1000:
        raise ValueError("Expected 1–1000 observations.")
    result = {}
    skipped = 0
    for item in rows:
        if not isinstance(item, dict):
            raise ValueError("Invalid observation.")
        event = dict(source=source, sensor=sensor, interface=interface, subnet=str(net),
                     protocol=None, peer_address=None, rule_id=None, rule_level=None,
                     packet_count=None, byte_count=None)
        token = None
        if source in {"neighbors", "dhcp"}:
            if item.get("state") not in {"REACHABLE", "STALE", "DELAY", "PROBE", "PERMANENT"}:
                skipped += 1
                continue
            if not isinstance(item.get("ip"), str):
                raise ValueError("Invalid neighbor address.")
            address = ipaddress.ip_address(item["ip"])
            if address not in net or address.is_multicast or address.is_unspecified:
                raise ValueError("Neighbor outside the approved LAN.")
            event.update(kind="dhcp" if source == "dhcp" else "discovered", local_address=str(address))
            if source == "neighbors" and "mac_address" in item:
                mac = item["mac_address"]
                if not isinstance(mac, str) or not re.fullmatch(r"[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}", mac):
                    raise ValueError("Invalid neighbor MAC")
                event.update(mac_address=mac.lower(), neighbor_state=item["state"])
        else:
            kind = item.get("event_type")
            if kind not in {"alert", "flow", "dns"}:
                skipped += 1
                continue
            if not all(isinstance(item.get(field), str) for field in ("src_ip", "dest_ip")):
                raise ValueError("Invalid sensor address.")
            a, b = ipaddress.ip_address(item["src_ip"]), ipaddress.ip_address(item["dest_ip"])
            if a not in net and b not in net:
                skipped += 1
                continue
            local, peer = (a, b) if a in net else (b, a)
            if local.is_multicast or local.is_unspecified:
                skipped += 1
                continue
            event.update(kind=kind, local_address=str(local), peer_address=str(peer) if peer in net else None)
            proto = item.get("proto")
            if proto in PROTOCOLS:
                event["protocol"] = proto
            if kind == "alert":
                body = item.get("alert")
                if not isinstance(body, dict):
                    raise ValueError("Missing alert metadata.")
                event["rule_id"] = str(bounded_int(body.get("signature_id"), 2**32 - 1))
                event["rule_level"] = bounded_int(body.get("severity"), 255)
            elif kind == "flow":
                flow = item.get("flow")
                if not isinstance(flow, dict):
                    raise ValueError("Missing flow metadata.")
                event["packet_count"] = bounded_int(flow.get("pkts_toserver")) + bounded_int(flow.get("pkts_toclient"))
                event["byte_count"] = bounded_int(flow.get("bytes_toserver")) + bounded_int(flow.get("bytes_toclient"))
            elif kind == "dns":
                # Retain only a known response category, never domain or query values.
                dns = item.get("dns")
                if isinstance(dns, dict) and dns.get("rcode") in {"NOERROR", "NXDOMAIN", "SERVFAIL", "REFUSED"}:
                    event["rule_id"] = dns["rcode"]
            # Stable vendor identity is hashed, never retained in clear text.
            token = bounded_int(item["flow_id"], 2**64 - 1) if "flow_id" in item else None
        stamp = timestamp(item.get("timestamp"), now)
        event["observed_at"] = stamp
        identity = dict(event, observed_at=stamp.isoformat(), source_token=token)
        key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        result[key] = dict(event, event_key=key)
    return list(result.values()), skipped


def import_events(session, organization_id, events, now):
    from sqlalchemy import delete, text
    from sqlalchemy.dialects.postgresql import insert
    from app.models.local_security import LocalNetworkEvent
    # Serialize local imports and expire only this organization's metadata.
    session.execute(text("SELECT pg_advisory_xact_lock(18882148)"))
    session.execute(delete(LocalNetworkEvent).where(
        LocalNetworkEvent.organization_id == organization_id,
        LocalNetworkEvent.observed_at < now - RETENTION,
    ))
    if not events:
        return 0
    result = session.execute(insert(LocalNetworkEvent).values(
        [dict({"mac_address": None, "neighbor_state": None}, **event, organization_id=organization_id) for event in events]
    ).on_conflict_do_nothing(index_elements=["organization_id", "event_key"]).returning(LocalNetworkEvent.id))
    return len(list(result.scalars()))


def recent_events(session, organization_id, now, limit=100):
    from sqlalchemy import select
    from app.models.local_security import LocalNetworkEvent
    return session.scalars(select(LocalNetworkEvent).where(
        LocalNetworkEvent.organization_id == organization_id,
        LocalNetworkEvent.observed_at >= now - RETENTION,
    ).order_by(LocalNetworkEvent.observed_at.desc(), LocalNetworkEvent.event_key).limit(limit)).all()
