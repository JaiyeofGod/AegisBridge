"""Unattended local collectors using an OS-protected service credential."""
import argparse
import json
import os
from pathlib import Path
import stat
import time
from urllib.error import HTTPError, URLError

from deploy.local import network_watch as watch, passive_router


def credentials():
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    if not directory:
        raise ValueError("Systemd credential directory required.")
    with watch.regular(Path(directory) / "local-account") as (stream, info):
        if stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("Credential must be private.")
        raw = stream.read(8193)
    if len(raw) > 8192:
        raise ValueError("Credential size exceeded.")
    data = json.loads(raw)
    if (not isinstance(data, dict) or set(data) != {"email", "password"}
            or any(not isinstance(v, str) or not v or len(v) > 1024 for v in data.values())):
        raise ValueError("Invalid credential.")
    return data


def run(port, interval, action, once=False):
    if not 5 <= interval <= 3600:
        raise ValueError("Interval outside bounds.")
    account = credentials()
    while True:
        session = watch.LocalSession(port)
        try:
            session.login(**account)
            action(session)
        except HTTPError as error:
            if error.code not in (408, 429, 500, 502, 503, 504):
                raise
            print("Transient local API failure; checkpoint retained.", flush=True)
            if once:
                raise
        except (URLError, TimeoutError):
            print("Local API unavailable; checkpoint retained.", flush=True)
            if once:
                raise
        finally:
            session.close()
        if once:
            return
        time.sleep(interval)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=["suricata", "dhcp", "openwrt", "sigma"], required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--subnet")
    parser.add_argument("--router-config", type=Path)
    parser.add_argument("--sensor")
    parser.add_argument("--interface")
    parser.add_argument("--rules-sha256")
    parser.add_argument("--event-source", choices=["wazuh", "suricata"])
    parser.add_argument("--port", type=int, default=8788)
    parser.add_argument("--interval", type=int, default=300)
    parser.add_argument("--authorized", action="store_true")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    try:
        if not args.authorized:
            raise ValueError("Authorization required.")
        if args.kind == "sigma":
            from deploy.local import sigma_watch
            if not args.rules_sha256 or not args.event_source:
                raise ValueError("Rule digest and event source required.")
            binding = watch.digest(json.dumps([args.kind, args.rules_sha256, args.event_source, args.port]).encode())
            with watch.locked_state(args.state) as path:
                run(args.port, args.interval, lambda s: sigma_watch.poll(
                    args.source, args.rules_sha256, args.event_source, path, binding, s.request), args.once)
        else:
            net = passive_router.subnet(args.subnet)
            if not all(watch.LABEL.fullmatch(v or "") for v in (args.sensor, args.interface)):
                raise ValueError("Invalid labels.")
            if args.kind != "suricata" and net.version != 4:
                raise ValueError("IPv4 lease scope required.")
            binding = watch.digest(json.dumps([str(args.source.absolute()), args.kind, str(net),
                                              args.sensor, args.interface, args.port, str(args.router_config)]).encode())
            with watch.locked_state(args.state) as path:
                if args.kind == "openwrt":
                    from deploy.local import openwrt_watch
                    def action(s):
                        if args.router_config:
                            from deploy.local import openwrt_fetch
                            openwrt_fetch.fetch(args.router_config, net, args.source)
                        return openwrt_watch.poll(args.source, net, args.sensor, args.interface, path, binding, s.send)
                else:
                    action = lambda s: watch.poll(args.source, args.kind, net, args.sensor, args.interface, path, binding, s.send)
                run(args.port, args.interval, action, args.once)
    except KeyboardInterrupt:
        return
    except Exception:
        parser.exit(2, "Service stopped; verify private credential, source, scope and checkpoint. No raw data logged.\n")


if __name__ == "__main__":
    main()
