"""Opt-in IPv4 telemetry binding for an isolated, directly attached Linux lab."""
import ipaddress
import json
import re
import sys

from deploy.local import wazuh

PRIVATE = tuple(ipaddress.ip_network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
LOOPBACK = '      - "127.0.0.1:1514:1514"'
MARKER = " # aegisbridge-isolated-lab"
BINDING = re.compile(r'^      - "([0-9.]+):1514:1514"' + re.escape(MARKER) + r"$", re.M)


def private_ip(value):
    try:
        address = ipaddress.IPv4Address(value)
    except (ValueError, TypeError):
        raise ValueError("Use an explicit private RFC1918 IPv4 address.") from None
    if not any(address in network for network in PRIVATE):
        raise ValueError("Use an explicit private RFC1918 IPv4 address.")
    return address


def key_ip(value):
    """Accept an individual IPv4 or the vendor's equivalent /32 representation."""
    if value == "any":
        return value
    if value.endswith("/32"):
        value = value[:-3]
    return str(private_ip(value))


def ip_json(*args):
    output = wazuh.run(["ip", "-j", *args], capture_output=True, timeout=10).stdout
    result = json.loads(output)
    if not isinstance(result, list):
        raise ValueError("Cannot verify the isolated lab adapter.")
    return result


def isolated_interface(value):
    address = private_ip(value)
    matches = []
    for link in ip_json("-4", "address", "show"):
        for info in link.get("addr_info", []):
            if info.get("local") == str(address) and info.get("scope") == "global":
                interface = ipaddress.IPv4Interface(f"{address}/{info['prefixlen']}")
                if ("UP" not in link.get("flags", []) or link.get("ifname", "").startswith(
                        ("lo", "docker", "br-", "veth", "virbr"))):
                    raise ValueError("Select a dedicated UP lab adapter, not a Docker bridge.")
                matches.append((link["ifname"], interface))
    if len(matches) != 1:
        raise ValueError("The lab IPv4 must be assigned to exactly one local adapter.")
    dev, interface = matches[0]
    for family in ("-4", "-6"):
        if any(route.get("dev") == dev for route in ip_json(family, "route", "show", "default")):
            raise ValueError("Refusing an adapter with a default route. Use a separate isolated lab adapter.")
    if not any(interface.network.subnet_of(block) for block in PRIVATE):
        raise ValueError("The lab subnet must be entirely private.")
    if interface.network.prefixlen > 30 or address in (interface.network.network_address, interface.network.broadcast_address):
        raise ValueError("Use a usable host address on a private multi-host subnet.")
    return dev, interface


def peer_on_subnet(local, peer):
    dev, interface = isolated_interface(local)
    address = private_ip(peer)
    if (address not in interface.network or address in
            (interface.ip, interface.network.network_address, interface.network.broadcast_address)):
        raise ValueError("Endpoint must be a different usable address on the isolated lab subnet.")
    return dev


def binding(source):
    if source.count(LOOPBACK) != 1:
        raise ValueError("Managed loopback telemetry mapping unexpectedly changed.")
    matches = BINDING.findall(source)
    if len(matches) > 1 or source.count(":1514:1514") != 1 + len(matches):
        raise ValueError("Unexpected telemetry mapping; refusing broader exposure.")
    return str(private_ip(matches[0])) if matches else None


def update_binding(source, address):
    existing = binding(source)
    if address is None:
        return BINDING.sub("", source).replace(LOOPBACK + "\n\n", LOOPBACK + "\n")
    desired = str(private_ip(address))
    if existing and existing != desired:
        raise ValueError("Disable the previous lab binding before selecting another adapter.")
    if existing:
        return source
    return wazuh.replace_once(source, LOOPBACK, LOOPBACK + '\n      - "' + desired + ':1514:1514"' + MARKER)


def verify_binding(stack):
    address = binding((stack / "docker-compose.yml").read_text())
    if address:
        if not sys.platform.startswith("linux"):
            raise ValueError("Isolated lab binding currently requires native Linux.")
        isolated_interface(address)
    return address


def verify_registration(stack, peer):
    address = verify_binding(stack)
    if not address:
        raise ValueError("Enable the isolated lab telemetry binding first.")
    peer_on_subnet(address, peer)


def verify_endpoint(manager, source):
    dev = peer_on_subnet(source, manager)
    routes = ip_json("-4", "route", "get", str(private_ip(manager)))
    if (len(routes) != 1 or routes[0].get("dev") != dev or routes[0].get("gateway")
            or routes[0].get("prefsrc", routes[0].get("src")) != str(private_ip(source))):
        raise ValueError("The manager is not directly reachable from the key's assigned lab IPv4.")


def set_binding(address, approved, isolated):
    if not approved or (address is not None and not isolated):
        raise ValueError("Require --apply and, to enable, --isolated-lab for an authorized isolated VM network.")
    if not sys.platform.startswith("linux"):
        raise ValueError("Isolated lab binding currently requires a native Linux Docker host.")
    wazuh.check_local_docker()
    stack = wazuh.validated_home()
    if wazuh.run(["docker", "ps", "--filter", f"label=com.docker.compose.project={wazuh.PROJECT}",
                  "--filter", "label=com.docker.compose.service=wazuh.manager",
                  "--format", "{{.ID}}"], capture_output=True).stdout.strip():
        raise ValueError("Stop managed Wazuh before changing the lab binding.")
    if address is not None:
        isolated_interface(address)
    file = stack / "docker-compose.yml"
    if file.is_symlink():
        raise ValueError("Refusing symlinked managed configuration.")
    original = file.read_text()
    updated = update_binding(original, address)
    if updated != original:
        wazuh.replace_live_env(file, original, updated)
    print("Lab telemetry binding configured. Start managed Wazuh; no other ports were changed."
          if address else "Lab telemetry binding removed. Start managed Wazuh to restore loopback only.")
