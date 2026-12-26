"""Experimental Docker-free Linux Demo and isolated Live runner for an operator-prepared test VM.

No installer, download, root execution, or Wazuh enrollment. Requires
the pinned native tools and a built Demo frontend supplied by the operator.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import secrets
import signal
import socket
import stat
import subprocess
import sys
from pathlib import Path
from urllib.request import ProxyHandler, HTTPRedirectHandler, build_opener

from deploy.native.supervisor import ServiceFailure, Supervisor
from deploy.local.verify import verify

PORTS = (8787, 18000, 15432, 16379, 8333, 9333, 8080, 8888, 19333, 18080, 18888)
ROOT = Path(__file__).resolve().parents[2]
# No inherited credentials, proxy, Python or application variables.
BASE_PATH = "/usr/bin:/bin"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kw):
        return None


def available_ports(mode="demo"):
    sockets = []
    try:
        for port in ((8788,) + PORTS[1:] if mode == "live" else PORTS):
            s = socket.socket()
            sockets.append(s)
            # A completed TCP connection may remain in TIME_WAIT after a clean stop.
            # An actual listener still conflicts with bind/listen.
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", port))
            s.listen(1)
    except OSError as exc:
        raise ValueError("A native Demo port is already occupied; stop other deployments") from exc
    finally:
        for s in sockets:
            s.close()


def private_directory(path: Path):
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        raise ValueError("Native state must be an owner-only directory")


def write_new(path: Path, content: str):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(content)


def workspace(state: Path, mode="demo"):
    private_directory(state)
    marker = state / ("native-" + mode + ".json")
    keys = ("db", "broker", "session", "storage") + (("admin",) if mode == "demo" else ())
    if not marker.exists():
        if any(state.iterdir()):
            raise ValueError("Refusing to reuse a non-native workspace")
        values = {key: secrets.token_hex(32) for key in keys}
        values["schema"] = 1
        write_new(marker, json.dumps(values) + "\n")
    info = marker.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or info.st_nlink != 1):
        raise ValueError("Invalid native Demo workspace marker")
    values = json.loads(marker.read_text())
    if (set(values) != {"schema", *keys}
            or values["schema"] != 1 or any(not isinstance(values[k], str)
            or len(values[k]) != 64 or any(c not in "0123456789abcdef" for c in values[k])
            for k in keys)):
        raise ValueError("Invalid native Demo credentials")
    return values


def environment(state: Path, values: dict, mode="demo"):
    base = {"PATH": BASE_PATH, "HOME": str(state), "LANG": "C.UTF-8",
            "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    app = dict(base, PYTHONPATH=str(ROOT / "apps/api"), APP_ENV="local",
               AEGIS_LOCAL_LIVE="0",
               DATABASE_URL="postgresql+psycopg://aegis:" + values["db"] + "@127.0.0.1:15432/aegis",
               REDIS_URL="redis://:" + values["broker"] + "@127.0.0.1:16379/0",
               CELERY_BROKER_URL="redis://:" + values["broker"] + "@127.0.0.1:16379/0",
               SESSION_SECRET=values["session"], SESSION_COOKIE_NAME="aegis_demo_session",
               TRUSTED_HOSTS="127.0.0.1", CORS_ORIGINS="http://127.0.0.1:8787",
               S3_ENDPOINT_URL="http://127.0.0.1:8333", S3_BUCKET="aegis-native-demo",
               AWS_ACCESS_KEY_ID="aegisnativedemo", AWS_SECRET_ACCESS_KEY=values["storage"],
               AWS_EC2_METADATA_DISABLED="true", THREAT_INTEL_SYNC_ENABLED="false",
               VULNERABILITY_SYNC_ENABLED="false", WAZUH_ENABLED="false",
               LOCAL_MONITORING="false", LOCAL_FINDINGS="false")
    if mode == "live":
        app.update(AEGIS_LOCAL_LIVE="1", SESSION_COOKIE_NAME="aegis_live_session",
                   CORS_ORIGINS="http://127.0.0.1:8788", S3_BUCKET="aegis-native-live",
                   AWS_ACCESS_KEY_ID="aegisnativelive", OBJECT_STORAGE_PROVIDER="seaweedfs",
                   S3_ENDPOINT_URL="http://seaweedfs:8333")
        app["DATABASE_URL"] = app["DATABASE_URL"].replace("@127.0.0.1", "@postgres")
        for key in ("REDIS_URL", "CELERY_BROKER_URL"):
            app[key] = app[key].replace("@127.0.0.1", "@valkey")
    return base, app


def nginx_config(state: Path, dist: Path, mime: Path, mode="demo") -> str:
    # Reject characters that would change nginx's configuration syntax.
    for path in (state, dist, mime):
        if any(c in str(path) for c in ('"', '\\', '\n', '\r', '$', ';', '{', '}')):
            raise ValueError("Unsupported path in native nginx configuration")
    original = (ROOT / "deploy/local/default.conf").read_text()
    config = original.replace("listen 80;", "listen 127.0.0.1:" + ("8788" if mode == "live" else "8787") + ";").replace(
        "root /usr/share/nginx/html;", f'root "{dist}";').replace(
        "        resolver 127.0.0.11 valid=10s;\n        set $backend api:8000;\n"
        "        proxy_pass http://$backend;", "        proxy_pass http://127.0.0.1:18000;")
    if "api:8000" in config or "127.0.0.11" in config or "proxy_pass http://127.0.0.1:18000;" not in config:
        raise ValueError("Docker nginx configuration changed; review native adapter")
    return (f'pid "{state}/nginx.pid";\nerror_log stderr;\n'
            'events { worker_connections 256; }\nhttp {\n'
            f'include "{mime}";\naccess_log off;\n'
            f'client_body_temp_path "{state}/nginx-body";\n'
            f'proxy_temp_path "{state}/nginx-proxy";\n'
            f'fastcgi_temp_path "{state}/nginx-fastcgi";\n'
            f'uwsgi_temp_path "{state}/nginx-uwsgi";\n'
            f'scgi_temp_path "{state}/nginx-scgi";\n{config}\n}}\n')


def executable(path: Path) -> str:
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError("A required native executable is missing")
    return str(path)


def check_http(url: str) -> bool:
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(url, timeout=10) as r:
            return r.status == 200
    except OSError:
        return False


def command(argv, env, cwd, timeout=180):
    subprocess.run(argv, env=env, cwd=cwd, check=True, timeout=timeout,
                   stdin=subprocess.DEVNULL)


def run(args):
    if sys.platform != "linux" or os.geteuid() == 0 or not args.isolated_test_guest:
        raise ValueError("Use an unprivileged account in a prepared, WAN-disconnected Linux test guest")
    mode = getattr(args, "mode", "demo")
    if mode != "demo" and getattr(args, "show_demo_credentials", False):
        raise ValueError("Demo credential display is Demo-only")
    if mode == "live":
        from deploy.native.live import require_isolation, initialize_account, wazuh_environment
        require_isolation(bool(args.wazuh_reader))
    # Preview must never read an installed workspace or .env configuration.
    if (ROOT / ".env").exists():
        raise ValueError("Refusing a source checkout with .env")
    state = args.state.absolute()
    if state.is_symlink() or state == ROOT or state.is_relative_to(ROOT):
        raise ValueError("Use a separate private state path")
    # All paths supplied by the operator must be preinstalled and trusted.
    python = executable(args.python)
    pg = {name: executable(args.postgres_bin / name)
          for name in ("initdb", "postgres", "pg_isready", "createdb", "psql")}
    valkey = executable(args.valkey)
    weed = executable(args.weed)
    nginx = executable(args.nginx)
    if not args.dist.is_absolute() or not (args.dist / "index.html").is_file() or not args.mime.is_file():
        raise ValueError("Missing prebuilt Demo frontend or nginx MIME configuration")
    values = workspace(state, mode)
    lock = os.open(state / "native.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock, "w") as locked:
        fcntl.flock(locked, fcntl.LOCK_EX | fcntl.LOCK_NB)
        available_ports(mode)
        print("Native Demo port preflight passed.", flush=True)
        for folder in ("logs", "objects", "broker"):
            private_directory(state / folder)
        base, app = environment(state, values, mode)
        if mode == "live" and args.wazuh_reader:
            app.update(wazuh_environment(args.wazuh_reader))
        pg_env = dict(base, PGPASSWORD=values["db"])
        pgdata = state / "postgres"
        if not pgdata.exists():
            # A failed init is not silently discarded or retried over partial data.
            password_file = state / "initdb-password"
            write_new(password_file, values["db"] + "\n")
            try:
                command([pg["initdb"], "-D", str(pgdata), "-U", "aegis",
                         "--auth=scram-sha-256", "--pwfile", str(password_file)], base, state)
            finally:
                password_file.unlink(missing_ok=True)
        private_directory(pgdata)
        broker_conf = state / "valkey.conf"
        proxy_conf = state / "nginx.conf"
        # Generated configurations are immutable for this preview workspace.
        configs = {broker_conf: "bind 127.0.0.1\nport 16379\nprotected-mode yes\n"
                   "requirepass " + values["broker"] + "\n"
                   "dir " + json.dumps(str(state / "broker")) + "\n",
                   proxy_conf: nginx_config(state, args.dist, args.mime, mode)}
        for path, content in configs.items():
            if path.exists():
                if path.is_symlink() or path.read_text() != content:
                    raise ValueError("Native configuration changed; review in a fresh test workspace")
            else:
                write_new(path, content)
        with Supervisor(state / "logs") as supervisor:
            previous = {sig: signal.signal(sig, lambda *_: setattr(supervisor, "stopping", True))
                        for sig in (signal.SIGINT, signal.SIGTERM)}
            try:
                supervisor.start("postgres", [pg["postgres"], "-D", str(pgdata),
                    "-h", "127.0.0.1", "-p", "15432", "-k", str(state)], base, state)
                supervisor.wait_ready(lambda: subprocess.run(
                    [pg["pg_isready"], "-h", "127.0.0.1", "-p", "15432", "-U", "aegis"],
                    env=pg_env, cwd=state, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=5).returncode == 0)
                db = subprocess.run([pg["psql"], "-h", "127.0.0.1", "-p", "15432", "-U", "aegis",
                    "-d", "postgres", "-tAc", "SELECT 1 FROM pg_database WHERE datname='aegis'"],
                    check=True, env=pg_env, cwd=state, capture_output=True, text=True, timeout=15)
                if db.stdout.strip() != "1":
                    command([pg["createdb"], "-h", "127.0.0.1", "-p", "15432",
                             "-U", "aegis", "aegis"], pg_env, state)
                supervisor.start("valkey", [valkey, str(broker_conf)], base, state)
                storage_env = dict(base, AWS_ACCESS_KEY_ID=app["AWS_ACCESS_KEY_ID"],
                                   AWS_SECRET_ACCESS_KEY=values["storage"], S3_BUCKET=app["S3_BUCKET"],
                                   WEED_ADMIN_PASSWORD=values["storage"])
                supervisor.start("seaweedfs", [weed, "mini", "-ip=127.0.0.1",
                    "-ip.bind=127.0.0.1", "-dir=" + str(state / "objects"), "-s3.port=8333"],
                    storage_env, state)
                supervisor.wait_ready(lambda: check_http("http://127.0.0.1:9333/cluster/status"), label="storage")
                command([python, "-m", "alembic", "upgrade", "head"], app, ROOT)
                if mode == "demo":
                    command([python, "-m", "app.db.seed"], dict(app, AEGIS_DEV_ADMIN_PASSWORD=values["admin"]), ROOT)
                else:
                    initialize_account(python, app, ROOT, state, args.account_file,
                        getattr(args, "interactive_account", False),
                        host_recovery=getattr(args, "host_recovery", False),
                        recover=getattr(args, "recover_account", False))
                supervisor.start("api", [python, "-m", "uvicorn", "app.main:app", "--host",
                     "127.0.0.1", "--port", "18000"], app, ROOT)
                supervisor.wait_ready(lambda: check_http("http://127.0.0.1:18000/api/v1/health/ready"), timeout=240, label="API")
                supervisor.start("worker", [python, "-m", "celery", "-A",
                    "app.workers.celery_app:celery_app", "worker", "--pool=solo", "-Q",
                    "intelligence,integrations"], app, ROOT)
                if mode == "live":
                    supervisor.start("scheduler", [python, "-m", "celery", "-A",
                        "app.workers.celery_app:celery_app", "beat", "--schedule",
                        str(state / "beat")], app, state)
                supervisor.start("web", [nginx, "-p", str(state), "-c", str(proxy_conf),
                                          "-g", "daemon off;"], base, state)
                port = 8788 if mode == "live" else 8787
                supervisor.wait_ready(lambda: check_http(f"http://127.0.0.1:{port}/api/v1/health/live"), label="web")
                verify(mode)
                print(f"Native {mode} preview ready: http://127.0.0.1:{port}", flush=True)
                if mode == "demo":
                    print("Demo password is stored in the private native-demo.json state file.", flush=True)
                    if getattr(args, "show_demo_credentials", False):
                        from deploy.native.demo_credentials import deliver
                        try:
                            deliver(values["admin"])
                            print("Demo credentials displayed in the local host terminal.", flush=True)
                        except (OSError, ValueError):
                            print("Private Demo credential display failed; no credentials logged.", flush=True)
                supervisor.monitor()
            finally:
                for sig, handler in previous.items():
                    signal.signal(sig, handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("state", "python", "postgres-bin", "valkey", "weed", "nginx", "dist", "mime"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--isolated-test-guest", action="store_true",
                        help="Confirm operator-prepared, WAN-disconnected disposable Linux guest")
    parser.add_argument("--mode", choices=("demo", "live"), default="demo")
    account = parser.add_mutually_exclusive_group()
    account.add_argument("--account-file", type=Path)
    account.add_argument("--interactive-account", action="store_true")
    account.add_argument("--recover-account", action="store_true")
    parser.add_argument("--host-recovery", action="store_true")
    parser.add_argument("--wazuh-reader", type=Path)
    parser.add_argument("--show-demo-credentials", action="store_true")
    args = parser.parse_args()
    if args.mode != "demo" and args.show_demo_credentials:
        parser.error("Demo credential display is Demo-only")
    if args.mode == "demo" and (args.account_file or args.interactive_account or args.wazuh_reader or args.recover_account or args.host_recovery):
        parser.error("Account and Wazuh options are Live-only")
    try:
        run(args)
    except ServiceFailure as error:
        parser.exit(1, f"Native preview service failure: {error}. No data removed.\n")
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        # Never echo subprocess commands or environment variables that may contain secrets.
        reason = f" ({type(error).__name__})"
        if isinstance(error, OSError) and error.errno is not None:
            reason += f" errno={error.errno}"
        parser.exit(1, "Native preview failed" + reason + "; inspect private logs and state. No data removed.\n")


if __name__ == "__main__":
    main()
