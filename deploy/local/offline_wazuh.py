"""Prepare pinned Wazuh from verified local media, without Git or downloads on the target.

Linux host preview. Export on an independent trusted build host, then transfer
the bundle and the independently conveyed manifest digest. Never export live data.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from deploy.local import offline_bundle as bundle, wazuh

def release_images(revision):
    version = wazuh.STACK_RELEASES[revision]
    return tuple(f"wazuh/wazuh-{name}:{version}" for name in ("manager", "indexer", "dashboard")) + (wazuh.CERT_GENERATORS[revision],)


IMAGES = release_images(wazuh.REVISION)
GENERATOR = IMAGES[-1]
FILES = (
    "docker-compose.yml", "config/wazuh_cluster/wazuh_manager.conf",
    "config/wazuh_dashboard/wazuh.yml", "config/wazuh_dashboard/opensearch_dashboards.yml",
    "config/wazuh_indexer/wazuh.indexer.yml", "config/wazuh_indexer/internal_users.yml",
)
# Generate fresh RSA keys on the target. Preserve the vendor's required subject DNs.
# No vendor entrypoint, package manager or downloaded certificate script.
CERT_SCRIPT = wazuh.STRICT_CERTS + r"""
set -e
umask 077
cd /certificates
trap 'chown "$1" /certificates; chmod 0700 /certificates' EXIT
openssl req -new -x509 -newkey rsa:3072 -nodes -sha256 -days 3650 \
    -subj '/C=US/L=California/O=Wazuh/OU=Wazuh/CN=AegisBridge Local CA' \
    -addext 'basicConstraints=critical,CA:TRUE' \
    -addext 'keyUsage=critical,keyCertSign,cRLSign' \
    -addext 'subjectKeyIdentifier=hash' -keyout root-ca.key -out root-ca.pem
cp root-ca.pem root-ca-manager.pem
for name in admin wazuh.indexer wazuh.manager wazuh.dashboard; do
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$name-key.pem"
    openssl req -new -key "$name-key.pem" \
        -subj "/C=US/L=California/O=Wazuh/OU=Wazuh/CN=$name" -out "$name.csr"
    printf '%s\n' 'basicConstraints=critical,CA:FALSE' 'keyUsage=critical,digitalSignature,keyEncipherment' \
        'subjectKeyIdentifier=hash' 'authorityKeyIdentifier=keyid:always' > leaf.ext
    case "$name" in
        admin) echo 'extendedKeyUsage=clientAuth' >> leaf.ext ;;
        *) printf '%s\n' 'extendedKeyUsage=serverAuth,clientAuth' "subjectAltName=DNS:$name" >> leaf.ext ;;
    esac
    openssl x509 -req -in "$name.csr" -CA root-ca.pem -CAkey root-ca.key \
        -set_serial "0x$(openssl rand -hex 16)" -days 825 -sha256 -extfile leaf.ext -out "$name.pem"
    rm "$name.csr"
    uid=1000
    if [ "$name" = wazuh.manager ]; then uid=999; fi
    chown "$uid:$uid" "$name.pem" "$name-key.pem"
    chmod 0400 "$name.pem" "$name-key.pem"
done
rm leaf.ext
chown 999:999 root-ca-manager.pem
chmod 0400 root-ca-manager.pem
chmod 0444 root-ca.pem
chown "$1" root-ca.key
chmod 0600 root-ca.key
strict_verify .
"""


def get_source(checkout):
    """Read committed bytes only, never the working tree or existing local secrets."""
    files = {}
    for name in FILES:
        result = subprocess.run(["git", "-C", str(checkout), "show",
                                 wazuh.REVISION + ":single-node/" + name], check=True, capture_output=True)
        files[name] = result.stdout
    return files


def hashes(files):
    return {**{"wazuh-source/" + name: hashlib.sha512(raw).hexdigest() for name, raw in files.items()},
            "upstream-revision": hashlib.sha512(wazuh.REVISION.encode()).hexdigest()}


def load_source(folder):
    result = {}
    for name in FILES:
        path = folder / "wazuh-source" / name
        if any(p.is_symlink() for p in (path, *path.parents) if p != folder and folder in p.parents):
            raise ValueError("Linked Wazuh source is not allowed.")
        if not path.is_file() or path.stat().st_size > 1024 * 1024:
            raise ValueError("Missing or invalid Wazuh configuration.")
        with path.open("rb") as f:
            result[name] = f.read(1024 * 1024 + 1)
        if len(result[name]) > 1024 * 1024:
            raise ValueError("Oversize Wazuh configuration.")
    return result


def export_media(destination, checkout, docker):
    files = get_source(checkout)
    digest = bundle.export_bundle(destination, docker, images=IMAGES, configuration=hashes(files))
    try:
        for name, content in files.items():
            path = destination / "wazuh-source" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        return digest
    except BaseException:
        shutil.rmtree(destination)
        raise


def verify_media(folder, digest, docker):
    files = load_source(folder)
    configuration = hashes(files)
    manifest = bundle.read_manifest(folder, digest, images=IMAGES, configuration=configuration)
    if docker.platform() != manifest["platform"]:
        raise ValueError("Wazuh image architecture differs.")
    existing = docker.images()
    if not all(existing.get(name) == identity for name, identity in manifest["images"].items()):
        bundle.import_bundle(folder, digest, docker, images=IMAGES, configuration=configuration)
    docker.verify_images(manifest["images"], manifest["platform"])
    return files, manifest


def command(docker, stack, *args):
    env = {k: v for k, v in docker.env.items() if not k.startswith("COMPOSE_")}
    result = subprocess.run([*docker.command, "compose", "--project-name", wazuh.PROJECT,
                             "--env-file", "/dev/null", "-f", str(stack / "docker-compose.yml"), *args],
                            cwd=stack, env=env, text=True, capture_output=True, check=True)
    return result.stdout


def check_resources(docker, root, revision=wazuh.REVISION):
    info = json.loads(docker.run("info", "--format", "{{json .}}"))
    if any("rootless" in value for value in info.get("SecurityOptions", [])):
        raise ValueError("Rootless Wazuh is not supported.")
    wazuh.preflight(info, shutil.disk_usage(root).free)
    value = docker.run("run", "--rm", "--pull", "never", "--network", "none",
                       "--entrypoint", "/bin/cat", release_images(revision)[1], "/proc/sys/vm/max_map_count")
    if int(value.strip()) < 262144:
        raise ValueError("Docker kernel vm.max_map_count must be at least 262144.")


def bcrypt(docker, value):
    # Use the exact engine and never pull; keep the secret in the subprocess environment.
    env = dict(docker.env, AEGIS_HASH_PASSWORD=value)
    result = subprocess.run([*docker.command, "run", "--rm", "--pull", "never", "--network", "none",
        "-e", "AEGIS_HASH_PASSWORD", "-e", "JAVA_HOME=" + wazuh.INDEXER_JDK,
        "-e", "OPENSEARCH_JAVA_HOME=" + wazuh.INDEXER_JDK, "--entrypoint", "/bin/bash", IMAGES[1],
        "-c", 'exec bash /usr/share/wazuh-indexer/plugins/opensearch-security/tools/hash.sh -p "$AEGIS_HASH_PASSWORD"'],
        env=env, capture_output=True, text=True, check=True)
    matches = wazuh.HASH_PATTERN.findall(result.stdout)
    if len(matches) != 1:
        raise ValueError("Wazuh password hashing failed.")
    return matches[0]


def generate(docker, stack):
    directory = stack / "config/wazuh_indexer_ssl_certs"
    directory.mkdir(mode=0o700)
    docker.run("run", "--rm", "--pull", "never", "--network", "none", "--user", "0:0",
               "-v", str(directory) + ":/certificates", "--entrypoint", "/bin/bash",
               GENERATOR, "-ec", CERT_SCRIPT, "aegis-certs", f"{os.getuid()}:{os.getgid()}")
    if any(not (directory / name).is_file() or not (directory / name).stat().st_size for name in wazuh.CERT_FILES):
        raise ValueError("Incomplete local certificates.")


def ensure_network(docker):
    names = docker.run("network", "ls", "--format", "{{.Name}}").splitlines()
    if wazuh.LINK not in names:
        docker.run("network", "create", "--internal", "--label", "aegisbridge.managed=true", wazuh.LINK)
    network = json.loads(docker.run("network", "inspect", wazuh.LINK))[0]
    if network.get("Internal") is not True or (network.get("Labels") or {}).get("aegisbridge.managed") != "true":
        raise ValueError("Existing network is not a managed internal link.")


def prepare(folder, digest, docker, home=None):
    home = wazuh.HOME if home is None else Path(home)
    if not sys.platform.startswith("linux"):
        raise ValueError("Offline Wazuh provisioning currently requires a Linux host or Linux VM.")
    if home.exists() or home.is_symlink():
        raise ValueError("Existing Wazuh configuration will not be overwritten.")
    wazuh.private_directory(home.parent)
    # Refuse orphaned state before generating secrets.
    if (docker.run("ps", "-a", "--filter", "label=com.docker.compose.project=" + wazuh.PROJECT,
                   "--format", "{{.ID}}").strip()
            or any(n.startswith(wazuh.PROJECT + "_") for n in docker.run("volume", "ls", "--format", "{{.Name}}").splitlines())):
        raise ValueError("Existing Wazuh resources require their original configuration.")
    files, manifest = verify_media(folder, digest, docker)
    check_resources(docker, home.parent)
    with tempfile.TemporaryDirectory(prefix="wazuh-offline-", dir=home.parent) as tmp:
        stack = Path(tmp) / "stack"
        stack.mkdir(mode=0o700)
        for name, raw in files.items():
            target = stack / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        creds = {k: wazuh.password() for k in ("admin", "reader", "api", "dashboard")}
        compose = stack / "docker-compose.yml"
        compose.write_text(wazuh.hardened_compose(compose.read_text(), creds) + "  default:\n    internal: true\n")
        dashboard = stack / "config/wazuh_dashboard/wazuh.yml"
        dashboard.write_text(wazuh.replace_once(dashboard.read_text(), "MyS3cr37P450r.*-", creds["api"]))
        manager = stack / "config/wazuh_cluster/wazuh_manager.conf"
        # No online CTI refresh is attempted in the offline profile. Offline feed import is separate.
        config = wazuh.local_enrollment_config(wazuh.hardened_enrollment_ciphers(manager.read_text()))
        config = wazuh.replace_once(config, "<vulnerability-detection>\n    <enabled>yes</enabled>",
                                    "<vulnerability-detection>\n    <enabled>no</enabled>")
        manager.write_text(config)
        (stack / "config/wazuh_indexer/internal_users.yml").write_text(
            json.dumps(wazuh.users(creds, lambda value: bcrypt(docker, value))) + "\n")
        (stack / "credentials.json").write_text(json.dumps(creds) + "\n")
        (stack / "credentials.json").chmod(0o600)
        (stack / "revision").write_text(wazuh.REVISION + "\n")
        (stack / "offline-images.json").write_text(json.dumps(manifest) + "\n")
        generate(docker, stack)
        command(docker, stack, "config", "--quiet")
        if home.exists():
            raise ValueError("Concurrent Wazuh installation; no replacement attempted.")
        stack.rename(home)


def start(docker, home=None):
    home = wazuh.HOME if home is None else Path(home)
    if not home.is_dir() or home.is_symlink() or home.stat().st_mode & 0o077:
        raise ValueError("Prepare a private Wazuh installation first.")
    revision = wazuh.stack_revision(home)
    manifest = json.loads((home / "offline-images.json").read_text())
    if set(manifest["images"]) != set(release_images(revision)) or manifest["platform"] != docker.platform():
        raise ValueError("Incorrect offline Wazuh manifest.")
    docker.verify_images(manifest["images"], manifest["platform"])
    check_resources(docker, home.parent, revision)
    config = json.loads(command(docker, home, "config", "--format", "json"))
    if config["networks"]["default"].get("internal") is not True:
        raise ValueError("Wazuh network must remain internal.")
    if set(config["services"]) != {"wazuh.manager", "wazuh.indexer", "wazuh.dashboard"}:
        raise ValueError("Unexpected Wazuh services.")
    for service, values in config["services"].items():
        if values.get("image") != "wazuh/" + service.replace(".", "-") + ":" + wazuh.STACK_RELEASES[revision]:
            raise ValueError("Unexpected Wazuh image.")
        if values.get("network_mode") or set(values.get("networks", {})) - {"default", "aegis_link"}:
            raise ValueError("Unexpected Wazuh network.")
        if any(port.get("host_ip") != "127.0.0.1" or port.get("target") not in (1514, 5601)
               for port in values.get("ports", [])):
            raise ValueError("Unexpected exposed Wazuh port.")
    ensure_network(docker)
    command(docker, home, "up", "-d", "--no-build", "--pull", "never")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("export", "prepare", "start"))
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--upstream-checkout", type=Path)
    parser.add_argument("--manifest-sha512")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        docker = bundle.LocalDocker()
        if args.action == "export":
            if not args.directory or not args.upstream_checkout:
                parser.error("Export requires directory and pinned upstream checkout.")
            print(export_media(args.directory, args.upstream_checkout, docker))
        elif args.action == "prepare":
            if not args.apply or not args.directory or not args.manifest_sha512:
                parser.error("Prepare requires directory, independently trusted digest and --apply.")
            prepare(args.directory, args.manifest_sha512, docker)
            print("Prepared offline Wazuh. No agent enrolled.")
        else:
            if not args.apply:
                parser.error("Start requires --apply.")
            start(docker)
            print("Started offline Wazuh. Check readiness before connection.")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        sys.exit("Offline Wazuh operation failed. Verify local media, engine resources, permissions and existing state. No volumes were removed.")


if __name__ == "__main__":
    main()
