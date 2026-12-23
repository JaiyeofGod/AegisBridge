"""Native OpenWrt IPv4 ubus lease snapshot adapter (no router configuration changes)."""
from datetime import UTC, datetime
import ipaddress
import json
import os

from deploy.local import network_watch as watch


def addresses(raw, network):
    data = json.loads(raw)
    rows = data["dhcp_leases"]
    if not isinstance(rows, list) or len(rows) > watch.MAX_LINES:
        raise ValueError("Invalid OpenWrt lease list.")
    result = set()
    for row in rows:
        ip = ipaddress.IPv4Address(row["ipaddr"])
        expiry = row["expires"]
        if expiry is not False and (type(expiry) is not int or expiry < 0):
            raise ValueError("Invalid lease lifetime.")
        if ip in network and (expiry is False or expiry > 0):
            result.add(str(ip))
    return sorted(result)


def poll(source, network, sensor, interface, path, binding, send):
    # Router-native JSON is supplied by an authorized local exporter. No SSH
    # authentication material, hostnames or MAC addresses enter AegisBridge.
    with watch.regular(source) as (stream, info):
        raw = stream.read(watch.MAX_BATCH + 1)
        after = os.fstat(stream.fileno())
    if len(raw) > watch.MAX_BATCH or (info.st_size, info.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("Unstable or oversized OpenWrt snapshot.")
    ips = addresses(raw, network)
    mark = watch.digest(json.dumps(ips).encode())
    cursor = watch.load_state(path, binding)
    if cursor and cursor["digest"] == mark:
        return None
    stamp = datetime.fromtimestamp(info.st_mtime, UTC).isoformat()
    rows = [{"ip": ip, "state": "STALE", "timestamp": stamp} for ip in ips]
    result = send({"source": "dhcp", "sensor": sensor, "interface": interface,
                   "subnet": str(network), "authorized": True, "content": json.dumps(rows)}) if rows else None
    watch.save_state(path, binding, {"digest": mark})
    return result
