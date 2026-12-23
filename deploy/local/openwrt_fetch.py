"""Fetch a single explicitly configured router's native DHCP lease RPC over pinned SSH."""
import ipaddress
import json
from pathlib import Path
import re
import subprocess
import tempfile
import os
import resource

from deploy.local import network_watch as watch, openwrt_watch


def command(config, network):
    if not isinstance(config, dict) or set(config) != {"address", "user", "identity", "known_hosts"}:
        raise ValueError("Exact router configuration required.")
    address = ipaddress.IPv4Address(config["address"])
    if address not in network or address in (network.network_address, network.broadcast_address):
        raise ValueError("Router outside authorized scope.")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", config["user"]):
        raise ValueError("Invalid router account.")
    for key in ("identity", "known_hosts"):
        path = Path(config[key])
        if not path.is_absolute() or path.is_symlink() or not path.is_file() or any(c in str(path) for c in "\n\r"):
            raise ValueError("Explicit regular SSH files required.")
    return ["ssh", "-F", "/dev/null", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "GlobalKnownHostsFile=/dev/null", "-o", "UserKnownHostsFile="+config["known_hosts"],
            "-o", "IdentitiesOnly=yes", "-o", "PasswordAuthentication=no", "-o", "KbdInteractiveAuthentication=no",
            "-o", "ClearAllForwardings=yes", "-o", "ConnectTimeout=10", "-o", "RequestTTY=no",
            "-i", config["identity"], "-l", config["user"], "--", str(address),
            "ubus", "call", "luci-rpc", "getDHCPLeases"]


def fetch(config_path, network, output):
    with watch.regular(config_path) as (stream, _):
        raw = stream.read(8193)
    if len(raw) > 8192:
        raise ValueError("Oversized router configuration.")
    args = command(json.loads(raw), network)
    # Bound a misconfigured router's response before decoding. Linux-only.
    def limit():
        resource.setrlimit(resource.RLIMIT_FSIZE, (watch.MAX_BATCH+1, watch.MAX_BATCH+1))
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            subprocess.run(args, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.DEVNULL,
                           timeout=30, check=True, preexec_fn=limit)
            stream.seek(0)
            result = stream.read(watch.MAX_BATCH+1)
            if len(result) > watch.MAX_BATCH:
                raise ValueError("Router export exceeds limit.")
            openwrt_watch.addresses(result, network)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, output)
        finally:
            temporary.unlink(missing_ok=True)
