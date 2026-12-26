"""Opt-in, local-only Wazuh 4.x provisioning; never runs from normal startup."""
import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

VERSION = "4.14.12"
UPSTREAM = "https://github.com/wazuh/wazuh-docker.git"
REVISION = "08ed8401c0c2d15af5dbf9d165e0dfa0ff604878"
LEGACY_REVISION = "56ece955b1107b7b62823afae5b7057e1dab9d98"
STACK_RELEASES = {REVISION: VERSION, LEGACY_REVISION: "4.14.9"}
CERT_GENERATORS = {REVISION: "wazuh/wazuh-certs-generator:0.0.5",
                   LEGACY_REVISION: "wazuh/wazuh-certs-generator:0.0.4"}
PROJECT = "aegisbridge-managed-wazuh"
LINK = "aegisbridge-wazuh-link"
ROOT = Path(__file__).resolve().parents[2]
HOME = Path.home() / ".aegisbridge" / PROJECT
INDEXER_JDK = "/usr/share/wazuh-indexer/jdk"
HASH_PATTERN = re.compile(r"\$2[aby]\$\d{2}\$[./A-Za-z0-9]{53}")


def run(args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)


def private_directory(path):
    if path.is_symlink():
        raise ValueError("Refusing symlinked provisioning directory.")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.stat().st_mode & 0o077:
        raise ValueError("Provisioning directory must be accessible only by its owner.")


def preflight(info, free_bytes):
    if info.get("OSType") != "linux" or info.get("Architecture") not in (
        "x86_64", "amd64", "aarch64", "arm64"
    ):
        raise ValueError("Docker must run supported Linux containers.")
    if info.get("NCPU", 0) < 4 or info.get("MemTotal", 0) < 8 * 1024**3:
        raise ValueError("Allocate at least 4 CPUs and 8 GiB RAM to Docker.")
    if free_bytes < 50 * 1024**3:
        raise ValueError("At least 50 GiB free storage is required.")


def check_local_docker():
    host = os.environ.get("DOCKER_HOST")
    if not host:
        host = json.loads(run(["docker", "context", "inspect", "--format",
                               "{{json .Endpoints.docker.Host}}"], capture_output=True).stdout)
    if not isinstance(host, str) or not host.startswith("unix://"):
        raise ValueError("Managed Wazuh requires a local Unix Docker socket.")


def check_resources(version=VERSION):
    check_local_docker()
    info = json.loads(run(["docker", "info", "--format", "{{json .}}"], capture_output=True).stdout)
    if info.get("SecurityOptions") and any("rootless" in s for s in info["SecurityOptions"]):
        raise ValueError("Rootless Docker is not supported by this preview.")
    preflight(info, shutil.disk_usage(HOME.parent).free)
    # Check the actual Docker VM kernel without changing its settings.
    limit = run([
        "docker", "run", "--rm", "--network", "none",
        "--entrypoint", "/bin/cat", f"wazuh/wazuh-indexer:{version}",
        "/proc/sys/vm/max_map_count"
    ], capture_output=True).stdout.strip()
    if int(limit) < 262144:
        raise ValueError("Docker host vm.max_map_count must be at least 262144.")
    print("PASS Docker resources and kernel requirement")


def replace_once(value, before, after, count=1):
    if value.count(before) != count:
        raise ValueError("Pinned upstream configuration did not match expected layout.")
    return value.replace(before, after)


def password():
    return "Aa1!" + secrets.token_hex(24)


class IndexerHashError(ValueError):
    """Safe, actionable diagnostic without password or subprocess output."""


def bcrypt(value):
    env = dict(os.environ, AEGIS_HASH_PASSWORD=value)
    try:
        result = run([
            "docker", "run", "--rm", "--network", "none",
            "-e", "AEGIS_HASH_PASSWORD",
            "-e", f"JAVA_HOME={INDEXER_JDK}",
            "-e", f"OPENSEARCH_JAVA_HOME={INDEXER_JDK}",
            "--entrypoint", "/bin/bash",
            f"wazuh/wazuh-indexer:{VERSION}", "-c",
            'test -x "$JAVA_HOME/bin/java" && '
            'exec bash /usr/share/wazuh-indexer/plugins/opensearch-security/tools/hash.sh -p "$AEGIS_HASH_PASSWORD"'
        ], env=env, capture_output=True)
    except (OSError, subprocess.CalledProcessError):
        raise IndexerHashError("Wazuh indexer password hashing failed; check the pinned image and its bundled JDK.") from None
    matches = HASH_PATTERN.findall(result.stdout)
    if len(matches) != 1:
        raise IndexerHashError("Wazuh indexer did not return a single valid bcrypt hash.")
    return matches[0]


def hardened_compose(source, credentials):
    source = replace_once(source, "restart: always", 'restart: "no"', 3)
    # Only the local machine can send agent traffic. Enrollment and management
    # ports are not published; no untrusted device may self-enroll.
    source = replace_once(source, '      - "1514:1514"', '      - "127.0.0.1:1514:1514"')
    for mapping in ('      - "1515:1515"\n', '      - "514:514/udp"\n', '      - "55000:55000"\n'):
        source = replace_once(source, mapping, "")
    source = replace_once(source, '    ports:\n      - "9200:9200"\n',
                          "    networks: [default, aegis_link]\n")
    source = replace_once(source, "      - 443:5601", '      - "127.0.0.1:8443:5601"')
    source = replace_once(source, "INDEXER_PASSWORD=SecretPassword", "INDEXER_PASSWORD=" + credentials["admin"], 2)
    source = replace_once(source, "DASHBOARD_PASSWORD=kibanaserver", "DASHBOARD_PASSWORD=" + credentials["dashboard"])
    source = replace_once(source, "API_PASSWORD=MyS3cr37P450r.*-", "API_PASSWORD=" + credentials["api"], 2)
    return source + f"\nnetworks:\n  aegis_link:\n    external: true\n    name: {LINK}\n"


def users(credentials, hasher=bcrypt):
    # Remove all other vendor demo accounts instead of keeping default hashes.
    return {
        "_meta": {"type": "internalusers", "config_version": 2},
        "admin": {"hash": hasher(credentials["admin"]), "reserved": True, "backend_roles": ["admin"]},
        "kibanaserver": {"hash": hasher(credentials["dashboard"]), "reserved": True},
        "readall": {"hash": hasher(credentials["reader"]), "reserved": False, "backend_roles": ["readall"]},
    }


def compose(folder, *args, config="docker-compose.yml", **kwargs):
    env = {k: v for k, v in os.environ.items() if not k.startswith("COMPOSE_")}
    return run(["docker", "compose", "-p", PROJECT, "-f", config, *args], cwd=folder, env=env, **kwargs)


class CertificateGenerationError(ValueError):
    """Safe diagnostic for disposable certificate preparation failures."""


CERT_FILES = (
    "root-ca.pem", "root-ca-manager.pem", "admin.pem", "admin-key.pem",
    "wazuh.indexer.pem", "wazuh.indexer-key.pem",
    "wazuh.manager.pem", "wazuh.manager-key.pem",
    "wazuh.dashboard.pem", "wazuh.dashboard-key.pem",
)


# Reissue the pinned single-node certificates with their original keys and
# subjects. The vendor CA lacks RFC 5280 key usage, rejected by Python 3.13+.
# This script is also used to upgrade a stopped, already-prepared local stack.
STRICT_CERTS = r"""
strict_verify() {
    local dir="$1"
    openssl verify -x509_strict -CAfile "$dir/root-ca.pem" -purpose sslclient "$dir/admin.pem" &&
    openssl verify -x509_strict -CAfile "$dir/root-ca.pem" -purpose sslclient "$dir/wazuh.manager.pem" &&
    openssl verify -x509_strict -CAfile "$dir/root-ca.pem" -purpose sslclient "$dir/wazuh.indexer.pem" &&
    openssl verify -x509_strict -CAfile "$dir/root-ca.pem" -purpose sslserver -verify_hostname wazuh.indexer "$dir/wazuh.indexer.pem" &&
    openssl verify -x509_strict -CAfile "$dir/root-ca.pem" -purpose sslserver -verify_hostname wazuh.dashboard "$dir/wazuh.dashboard.pem"
}
stage_strict_certs() (
    set -e
    local old="$1" new="$2" name
    printf '%s\n' 'basicConstraints=critical,CA:TRUE' 'keyUsage=critical,keyCertSign,cRLSign' \
        'subjectKeyIdentifier=hash' 'authorityKeyIdentifier=keyid:always' > "$new/root.ext"
    test "$(openssl x509 -in "$old/root-ca.pem" -pubkey -noout)" = "$(openssl pkey -in "$old/root-ca.key" -pubout)"
    openssl x509 -in "$old/root-ca.pem" -signkey "$old/root-ca.key" -clrext -preserve_dates \
        -set_serial "0x$(openssl rand -hex 16)" -extfile "$new/root.ext" -out "$new/root-ca.pem"
    for name in admin wazuh.indexer wazuh.manager wazuh.dashboard; do
        test "$(openssl x509 -in "$old/$name.pem" -pubkey -noout)" = "$(openssl pkey -in "$old/$name-key.pem" -pubout)"
        printf '%s\n' 'basicConstraints=critical,CA:FALSE' 'keyUsage=critical,digitalSignature,keyEncipherment' \
            'subjectKeyIdentifier=hash' 'authorityKeyIdentifier=keyid:always' > "$new/leaf.ext"
        case "$name" in
            admin) echo 'extendedKeyUsage=clientAuth' >> "$new/leaf.ext" ;;
            *) printf '%s\n' 'extendedKeyUsage=serverAuth,clientAuth' "subjectAltName=DNS:$name" >> "$new/leaf.ext" ;;
        esac
        openssl x509 -in "$old/$name.pem" -CA "$new/root-ca.pem" -CAkey "$old/root-ca.key" \
            -clrext -preserve_dates -set_serial "0x$(openssl rand -hex 16)" -extfile "$new/leaf.ext" -out "$new/$name.pem"
    done
    strict_verify "$new"
    cp "$new/root-ca.pem" "$new/root-ca-manager.pem"
)
install_strict_certs() (
    set -e
    local owner="$1" repair="$2" work backup="" app_tmp="" name uid
    cd /certificates
    if [ "$repair" = yes ] && [ -e /app-ca/wazuh.pem ]; then
        test ! -L /app-ca/wazuh.pem
        test "$(cat /app-ca/wazuh.pem)" = "$(cat root-ca.pem)"
    fi
    if strict_verify .; then
        echo 'Certificates already pass strict verification'
        exit 0
    fi
    work=$(mktemp -d .aegis-strict.XXXXXX)
    trap 'rm -rf -- "$work"; if [ -n "$app_tmp" ]; then rm -f -- "$app_tmp"; fi' EXIT
    stage_strict_certs . "$work"
    # Save the old public certificates locally before modifying a prepared stack.
    # No private keys or credentials are copied.
    if [ "$repair" = yes ]; then
        backup=$(mktemp -d .aegis-ca-backup.XXXXXX)
        for name in root-ca root-ca-manager admin wazuh.indexer wazuh.manager wazuh.dashboard; do
            cp "$name.pem" "$backup/$name.pem"
            chown "$owner" "$backup/$name.pem"
            chmod 0600 "$backup/$name.pem"
        done
        chown "$owner" "$backup"
        chmod 0700 "$backup"
        if [ -e /app-ca/wazuh.pem ]; then
            app_tmp=$(mktemp /app-ca/.aegis-ca.XXXXXX)
            cp "$work/root-ca.pem" "$app_tmp"
            chown "$owner" "$app_tmp"
            chmod 0644 "$app_tmp"
        fi
    fi
    for name in root-ca root-ca-manager admin wazuh.indexer wazuh.manager wazuh.dashboard; do
        uid=1000
        case "$name" in root-ca-manager|wazuh.manager) uid=999 ;; esac
        chown "$uid:$uid" "$work/$name.pem"
        chmod 0400 "$work/$name.pem"
    done
    chmod 0444 "$work/root-ca.pem"
    for name in root-ca root-ca-manager admin wazuh.indexer wazuh.manager wazuh.dashboard; do
        mv -f "$work/$name.pem" "$name.pem"
    done
    if [ -n "$app_tmp" ]; then
        mv -f "$app_tmp" /app-ca/wazuh.pem
        app_tmp=""
    fi
    strict_verify .
)
"""


def generate_certificates(stack):
    directory = stack / "config/wazuh_indexer_ssl_certs"
    directory.mkdir(mode=0o700, exist_ok=True)
    # The pinned vendor generator lacks findutils and leaves the bind-mounted
    # directory owned by root with mode 0500. Restore the host owner's access
    # even on failure, so temporary preparation can always be cleaned up.
    # Keep the vendor service UID ownership on the leaf keys.
    owner = f"{os.getuid()}:{os.getgid()}"
    script = STRICT_CERTS + """
restore_directory() {
    chown "$1" /certificates
    chmod 0700 /certificates
}
trap 'restore_directory "$1"' EXIT
if ! command -v find >/dev/null 2>&1; then
    yum install -y findutils
fi
/entrypoint.sh
install_strict_certs "$1" no
# The CA certificate is public; the CA private keys remain local and private.
chmod 0444 /certificates/root-ca.pem
for key in root-ca.key root-ca-manager.key; do
    chown "$1" "/certificates/$key"
    chmod 0600 "/certificates/$key"
done
"""
    try:
        compose(stack, "run", "--rm", "--user", "0:0",
                "--entrypoint", "/bin/bash", "generator", "-ec", script, "aegis-certs", owner,
                config="generate-indexer-certs.yml", capture_output=True)
        if any(not (directory / name).is_file() or not (directory / name).stat().st_size
               for name in CERT_FILES):
            raise CertificateGenerationError("Wazuh certificate generation produced incomplete files.")
        # The unprivileged host process must be able to read the CA later.
        if b"-----BEGIN CERTIFICATE-----" not in (directory / "root-ca.pem").read_bytes():
            raise CertificateGenerationError("Wazuh certificate generation did not produce a readable CA.")
    except (OSError, subprocess.CalledProcessError):
        raise CertificateGenerationError(
            "Wazuh certificate generation failed; check the generator image, package connectivity and Docker permissions."
        ) from None
    print("PASS Wazuh certificates generated and verified")


def hardened_enrollment_ciphers(source):
    """Migrate the old vendor TLS 1.2 default; do not rewrite custom policies."""
    matches = re.findall(r"<auth>\s*[\s\S]*?</auth>", source)
    if len(matches) != 1:
        raise ValueError("Unexpected managed enrollment configuration.")
    auth = matches[0]
    ciphers = re.findall(r"<ciphers>([^<]*)</ciphers>", auth)
    if not ciphers:
        return source  # Wazuh 4.14.12's built-in default applies.
    if len(ciphers) != 1:
        raise ValueError("Unexpected enrollment cipher configuration.")
    old = "HIGH:!ADH:!EXP:!MD5:!RC4:!3DES:!CAMELLIA:@STRENGTH"
    if ciphers[0] == old:
        return source.replace(auth, auth.replace("<ciphers>" + old + "</ciphers>",
                              "<ciphers>" + old.replace(":@STRENGTH", ":!kRSA:@STRENGTH") + "</ciphers>"), 1)
    if "!kRSA" not in ciphers[0].split(":"):
        raise ValueError("Custom enrollment cipher policy requires review to exclude static RSA.")
    return source


def local_enrollment_config(source):
    # authd must run for manage_agents to register the agent in global.db.
    # Keep its local Unix socket but explicitly disable TCP enrollment.
    old = "<auth>\n    <disabled>yes</disabled>"
    vendor = "<auth>\n    <disabled>no</disabled>"
    local = vendor + "\n    <remote_enrollment>no</remote_enrollment>"
    if source.count(local) == 1 and source.count("<remote_enrollment>") == 1:
        return source
    if "<remote_enrollment>" in source:
        raise ValueError("Refusing to replace an existing enrollment configuration.")
    if source.count("<auth>") != 1:
        raise ValueError("Unexpected managed enrollment configuration.")
    if old in source:
        source = replace_once(source, old, local)
    else:
        source = replace_once(source, vendor, local)
    if "<use_password>no</use_password>" in source:
        source = replace_once(source, "<use_password>no</use_password>", "<use_password>yes</use_password>")
    return source


def enable_local_enrollment():
    stack = validated_home()
    check_local_docker()
    running = run(["docker", "ps", "--filter", f"label=com.docker.compose.project={PROJECT}",
                   "--filter", "label=com.docker.compose.service=wazuh.manager",
                   "--format", "{{.ID}}"], capture_output=True).stdout.strip()
    if running:
        raise ValueError("Stop the managed Wazuh manager before updating enrollment configuration.")
    config = stack / "config/wazuh_cluster/wazuh_manager.conf"
    if config.is_symlink():
        raise ValueError("Refusing symlinked manager configuration.")
    original = config.read_text()
    updated = local_enrollment_config(original)
    if original != updated:
        fd, name = tempfile.mkstemp(dir=config.parent, prefix=".aegis-enrollment-")
        try:
            with os.fdopen(fd, "w") as out:
                out.write(updated)
                out.flush()
                os.fsync(out.fileno())
                os.fchmod(out.fileno(), config.stat().st_mode & 0o777)
            if config.read_text() != original:
                raise ValueError("Manager configuration changed during update.")
            os.replace(name, config)
        finally:
            Path(name).unlink(missing_ok=True)
    print("Local enrollment configured. TCP enrollment remains disabled. Restart managed Wazuh.")


def check_enrollment_daemon(stack):
    config = (stack / "config/wazuh_cluster/wazuh_manager.conf").read_text()
    if local_enrollment_config(config) != config:
        raise ValueError("Enable local enrollment before adding agents.")
    # The vendor status command can report optional stopped daemons. Check
    # the specific required services, not the collective exit status.
    try:
        status = compose(stack, "exec", "-T", "wazuh.manager", "/var/ossec/bin/wazuh-control",
                         "status", capture_output=True, timeout=15).stdout
    except subprocess.CalledProcessError as error:
        status = error.stdout or ""
    lines = {line.strip() for line in status.splitlines()}
    if not {"wazuh-authd is running...", "wazuh-db is running..."}.issubset(lines):
        raise ValueError("Local enrollment daemon or database is not running; do not add an agent.")


def prepare():
    if HOME.exists():
        raise ValueError("Managed stack already exists. Use start/status; never replace its secrets.")
    private_directory(HOME.parent)
    check_resources()
    with tempfile.TemporaryDirectory(prefix="wazuh-prepare-", dir=HOME.parent) as tmp:
        checkout = Path(tmp) / "source"
        run(["git", "clone", "--depth", "1", "--branch", "v" + VERSION, UPSTREAM, str(checkout)])
        revision = run(["git", "rev-parse", "HEAD"], cwd=checkout, capture_output=True).stdout.strip()
        if revision != REVISION:
            raise ValueError("Upstream tag did not match the pinned commit.")
        stack = checkout / "single-node"
        creds = {name: password() for name in ("admin", "dashboard", "api", "reader")}
        file = stack / "docker-compose.yml"
        file.write_text(hardened_compose(file.read_text(), creds))
        dashboard = stack / "config/wazuh_dashboard/wazuh.yml"
        dashboard.write_text(replace_once(dashboard.read_text(), "MyS3cr37P450r.*-", creds["api"]))
        internal = stack / "config/wazuh_indexer/internal_users.yml"
        # JSON is valid YAML; hash strings contain no Compose interpolation.
        internal.write_text(json.dumps(users(creds), indent=2) + "\n")
        manager = stack / "config/wazuh_cluster/wazuh_manager.conf"
        manager.write_text(local_enrollment_config(hardened_enrollment_ciphers(manager.read_text())))
        (stack / "credentials.json").write_text(json.dumps(creds) + "\n")
        (stack / "credentials.json").chmod(0o600)
        (stack / "revision").write_text(REVISION + "\n")
        # Validate before generating certificates; do not display rendered config.
        compose(stack, "config", "--quiet", capture_output=True)
        generate_certificates(stack)
        stack.rename(HOME)
        HOME.chmod(0o700)
    print("Prepared local Wazuh stack. Run start when ready.")


def stack_revision(folder):
    marker = folder / "revision"
    if marker.is_symlink() or not marker.is_file():
        raise ValueError("Missing managed stack revision.")
    revision = marker.read_text().strip()
    if revision not in STACK_RELEASES:
        raise ValueError("Managed stack revision differs. Do not overwrite existing state.")
    return revision


def validated_home():
    if not HOME.is_dir() or HOME.is_symlink() or HOME.stat().st_mode & 0o077:
        raise ValueError("Prepare a private managed Wazuh stack first.")
    stack_revision(HOME)
    return HOME


def ensure_network():
    result = subprocess.run(["docker", "network", "inspect", LINK], text=True, capture_output=True)
    if result.returncode:
        run(["docker", "network", "create", "--internal", "--label", "aegisbridge.managed=true", LINK],
            capture_output=True)
    else:
        network = json.loads(result.stdout)[0]
        if not network.get("Internal") or (network.get("Labels") or {}).get("aegisbridge.managed") != "true":
            raise ValueError("Existing connection network is not the managed internal network.")


def start():
    stack = validated_home()
    revision = stack_revision(stack)
    if revision != REVISION:
        print("WARNING: existing 4.14.9 managed stack; backup and validated migration required before production.")
    if (stack / "offline-images.json").exists():
        from deploy.local import offline_wazuh, offline_bundle
        offline_wazuh.start(offline_bundle.LocalDocker(), stack)
        print("Started verified offline Wazuh. Check readiness before connection.")
        return
    check_resources(STACK_RELEASES[revision])
    from deploy.local.lab_network import verify_binding
    verify_binding(stack)
    ensure_network()
    compose(stack, "up", "-d")
    print("Containers started; use status to check initialization. No agents enrolled yet.")


def connection_values(creds):
    return {
        "LIVE_MANAGED_WAZUH": "true",
        "LIVE_WAZUH": "true",
        "LIVE_INDEXER": "https://wazuh.indexer:9200",
        "LIVE_READER": "readall",
        "LIVE_PASSWORD": creds["reader"],
        # Enable findings separately after Wazuh's vulnerability index exists.
        "LIVE_FINDINGS": "false",
        "LIVE_MONITORING": "false",
    }


def connected_env(original, values):
    lines = original.splitlines()
    entries = {}
    for i, line in enumerate(lines):
        if "=" in line and not line.startswith("#"):
            name, value = line.split("=", 1)
            if name in entries:
                raise ValueError("Duplicate configuration key.")
            entries[name] = (i, value)
    if entries.get("LIVE_MANAGED_WAZUH", (0, ""))[1] == "true":
        if all(entries.get(k, (0, None))[1] == v for k, v in values.items()
               if k not in ("LIVE_FINDINGS", "LIVE_MONITORING")):
            if any(entries.get(k, (0, "false"))[1] not in ("false", "true")
                   for k in ("LIVE_FINDINGS", "LIVE_MONITORING")):
                raise ValueError("Invalid managed sync settings.")
            return original
        raise ValueError("Existing managed settings differ; do not overwrite.")
    for name in ("LIVE_WAZUH", "LIVE_FINDINGS", "LIVE_MONITORING"):
        if entries.get(name, (0, "false"))[1] not in ("false", ""):
            raise ValueError("Existing Wazuh integration must be disconnected manually.")
    for name in ("LIVE_INDEXER", "LIVE_READER", "LIVE_PASSWORD", "LIVE_MANAGER",
                 "LIVE_MANAGER_USER", "LIVE_MANAGER_PASSWORD"):
        if entries.get(name, (0, ""))[1]:
            raise ValueError("Existing Wazuh configuration must not be overwritten.")
    for name, value in values.items():
        if name in entries:
            lines[entries[name][0]] = f"{name}={value}"
        else:
            lines.append(f"{name}={value}")
    return "\n".join(lines) + "\n"


class CertificateConnectionError(ValueError):
    """Safe, actionable CA installation diagnostic."""


def ensure_ca_directory(root):
    # The worker binds this directory even when Wazuh is disabled. Create it
    # as the launching user, not as a side effect of Docker's bind mount.
    directory = root / "deploy/local/certs"
    if directory.is_symlink():
        raise CertificateConnectionError("Refusing a symlinked Live CA directory.")
    try:
        directory.mkdir(mode=0o755, parents=True)
        directory.chmod(0o755)
    except FileExistsError:
        if not directory.is_dir() or directory.is_symlink():
            raise CertificateConnectionError("Live CA path must be a real directory.") from None
    return directory


def install_ca(root, source):
    directory = ensure_ca_directory(root)
    ca = directory / "wazuh.pem"
    if ca.is_symlink():
        raise CertificateConnectionError("Refusing a symlinked Wazuh CA.")
    data = source.read_bytes()
    if ca.exists():
        if ca.read_bytes() != data:
            raise CertificateConnectionError("Refusing to replace an existing CA.")
        return
    try:
        with ca.open("xb") as out:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), 0o644)
            os.fsync(out.fileno())
    except PermissionError:
        raise CertificateConnectionError(
            "Cannot write Live CA directory. If Docker created it as root, stop Live and run "
            'sudo chown "$(id -u):$(id -g)" deploy/local/certs from the repository, then retry.'
        ) from None


def connect():
    stack = validated_home()
    check_local_docker()
    ensure_network()
    # Do not modify running installations or replace external integrations.
    local = ROOT / ".env.aegis-live.local"
    if not local.is_file() or local.is_symlink():
        raise ValueError("Initialize the Live workspace first.")
    running = run(["docker", "ps", "--filter", "label=com.docker.compose.project=aegisbridge-live",
                   "--format", "{{.ID}}"], capture_output=True).stdout.strip()
    if running:
        raise ValueError("Stop Live before connecting the managed indexer.")
    values = connection_values(json.loads((stack / "credentials.json").read_text()))
    original = local.read_text()
    updated = connected_env(original, values)
    install_ca(ROOT, stack / "config/wazuh_indexer_ssl_certs/root-ca.pem")
    replace_live_env(local, original, updated)
    print("Managed indexer configured. Start Live, then run check-wazuh. No agent is enrolled.")


def replace_live_env(local, original, updated):
    # Atomic replacement; database, session and storage credentials stay unchanged.
    fd, name = tempfile.mkstemp(dir=local.parent, prefix=".env.aegis-managed-", suffix=".local")
    try:
        with os.fdopen(fd, "w") as out:
            out.write(updated)
            out.flush()
            os.fsync(out.fileno())
        if local.read_text() != original:
            raise ValueError("Configuration changed during setup.")
        os.replace(name, local)
    finally:
        Path(name).unlink(missing_ok=True)


def sync_env(original, credentials):
    """Enable managed read-only polling; never overwrite other integrations."""
    values = connection_values(credentials)
    if connected_env(original, values) != original:
        raise ValueError("Connect the managed indexer before enabling sync.")
    entries = dict(line.split("=", 1) for line in original.splitlines()
                   if "=" in line and not line.startswith("#"))
    if any(entries.get(key) for key in ("LIVE_MANAGER", "LIVE_MANAGER_USER", "LIVE_MANAGER_PASSWORD")):
        raise ValueError("Existing manager integration must not be replaced.")
    lines = original.splitlines()
    for key in ("LIVE_MONITORING", "LIVE_FINDINGS"):
        for i, line in enumerate(lines):
            if line.startswith(key + "="):
                lines[i] = key + "=true"
                break
        else:
            lines.append(key + "=true")
    return "\n".join(lines) + "\n"


def enable_sync():
    stack = validated_home()
    check_local_docker()
    local = ROOT / ".env.aegis-live.local"
    if not local.is_file() or local.is_symlink():
        raise ValueError("Initialize Live and connect the managed indexer first.")
    if run(["docker", "ps", "--filter", "label=com.docker.compose.project=aegisbridge-live",
            "--format", "{{.ID}}"], capture_output=True).stdout.strip():
        raise ValueError("Stop Live before enabling managed inventory and findings polling.")
    original = local.read_text()
    updated = sync_env(original, json.loads((stack / "credentials.json").read_text()))
    replace_live_env(local, original, updated)
    print("Managed inventory and vulnerability polling enabled. Restart Live and check-wazuh.")


def repair_certificates():
    stack = validated_home()
    check_local_docker()
    for project in ("aegisbridge-live", PROJECT):
        running = run(["docker", "ps", "--filter", f"label=com.docker.compose.project={project}",
                       "--format", "{{.ID}}"], capture_output=True).stdout.strip()
        if running:
            raise CertificateGenerationError("Stop both Live and managed Wazuh before repairing certificates.")
    directory = stack / "config/wazuh_indexer_ssl_certs"
    ca_directory = ensure_ca_directory(ROOT)
    ca = ca_directory / "wazuh.pem"
    if ca.is_symlink() or (ca.exists() and ca.read_bytes() != (directory / "root-ca.pem").read_bytes()):
        raise CertificateGenerationError("Existing Live CA differs; refusing to replace it.")
    owner = f"{os.getuid()}:{os.getgid()}"
    try:
        run(["docker", "run", "--rm", "--network", "none", "--user", "0:0",
             "-v", f"{directory}:/certificates", "-v", f"{ca_directory}:/app-ca",
             "--entrypoint", "/bin/bash", CERT_GENERATORS[stack_revision(stack)],
             "-ec", STRICT_CERTS + '\ninstall_strict_certs "$1" yes', "aegis-certs", owner],
            capture_output=True)
    except (OSError, subprocess.CalledProcessError):
        raise CertificateGenerationError(
            "Strict certificate repair did not complete. Leave both stacks stopped; existing certificate backups, keys and volumes were not removed."
        ) from None
    print("PASS strict Wazuh certificate repair. Existing credentials, keys and volumes retained.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preflight", "prepare", "repair-certificates", "enable-local-enrollment", "start", "status", "stop", "connect", "agents", "enroll", "register", "revoke-agent", "replace-agent", "wait-agent", "enable-sync", "enable-lab-network", "disable-lab-network"])
    parser.add_argument("--name")
    parser.add_argument("--agent-id")
    parser.add_argument("--new-name")
    parser.add_argument("--reason", choices=("lost", "retired", "replacement"))
    parser.add_argument("--wait-seconds", type=int, default=120)
    parser.add_argument("--bind-ip")
    parser.add_argument("--agent-ip")
    parser.add_argument("--isolated-lab", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if os.name != "posix":
        sys.exit("Use WSL2 with Docker integration and a private Linux home directory on Windows.")
    try:
        if args.action == "preflight":
            private_directory(HOME.parent)
            check_resources()
        elif args.action == "prepare":
            prepare()
        elif args.action == "repair-certificates":
            repair_certificates()
        elif args.action == "enable-local-enrollment":
            enable_local_enrollment()
        elif args.action == "start":
            start()
        elif args.action == "connect":
            connect()
        elif args.action == "enable-sync":
            enable_sync()
        elif args.action in ("enable-lab-network", "disable-lab-network"):
            from deploy.local.lab_network import set_binding
            try:
                if args.action == "enable-lab-network" and not args.bind_ip:
                    raise ValueError("Supply the isolated lab adapter IPv4 with --bind-ip.")
                set_binding(args.bind_ip if args.action == "enable-lab-network" else None,
                            args.apply, args.isolated_lab)
            except ValueError as error:
                sys.exit(str(error))
        elif args.action in ("revoke-agent", "replace-agent"):
            from deploy.local.enrollment import revoke, replace_agent
            try:
                if args.action == "revoke-agent":
                    revoke(args.name, args.agent_id, args.reason, args.apply)
                else:
                    replace_agent(args.name, args.agent_id, args.new_name, args.apply, agent_ip=args.agent_ip)
            except ValueError as error:
                sys.exit(str(error))
        elif args.action == "wait-agent":
            from deploy.local.enrollment import wait_active
            try:
                if not wait_active(args.name, args.agent_id, args.wait_seconds):
                    sys.exit(1)
            except ValueError as error:
                sys.exit(str(error))
        elif args.action == "register":
            from deploy.local.enrollment import register
            try:
                register(args.name, args.apply, agent_ip=args.agent_ip)
            except ValueError as error:
                sys.exit(str(error))
        elif args.action in ("agents", "enroll"):
            check_local_docker()
            stack = validated_home()
            if args.action == "enroll":
                if not sys.stdin.isatty():
                    raise ValueError("Use a private interactive terminal for enrollment.")
                check_enrollment_daemon(stack)
                print("Only enroll an authorized endpoint. Keep the generated client key private.")
                compose(stack, "exec", "wazuh.manager", "/var/ossec/bin/manage_agents")
            else:
                compose(stack, "exec", "-T", "wazuh.manager", "/var/ossec/bin/agent_control", "-l")
        else:
            check_local_docker()
            compose(validated_home(), "ps" if args.action == "status" else "stop")
    except (IndexerHashError, CertificateGenerationError, CertificateConnectionError) as error:
        sys.exit(str(error))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        sys.exit("Managed Wazuh action did not complete. Check Docker, host resources and private configuration; existing volumes were not removed.")


if __name__ == "__main__":
    main()

