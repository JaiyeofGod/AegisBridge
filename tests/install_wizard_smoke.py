"""Test actual offline wizard startup using cached, verified images in disposable CI."""
import json
import os
import secrets
import subprocess
import time
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from deploy.local import install_wizard as wizard, offline_bundle as bundle, workspace_lifecycle as life
from deploy.local.wazuh import ensure_ca_directory
from deploy.local import offline_wazuh, wazuh, workspace_upgrade as upgrade
from playwright.sync_api import sync_playwright


def monitor_restored(root, docker):
    """Connect real isolated Wazuh to a disposable restored Live worker."""
    source, media = root / "ci-source", root / "ci-media"
    subprocess.run(["git", "clone", "--depth", "1", "--branch", "v" + wazuh.VERSION,
                    wazuh.UPSTREAM, str(source)], check=True)
    files = offline_wazuh.get_source(source)
    for name, data in files.items():
        path = media / "wazuh-source" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    images = docker.images()
    manifest = dict(format=1, platform=docker.platform(),
                    images={name: images[name] for name in offline_wazuh.IMAGES},
                    configuration=offline_wazuh.hashes(files), archive_sha512="b"*128, archive_bytes=1)
    (media / bundle.MANIFEST).write_text(json.dumps(manifest))
    with patch.object(wazuh, "preflight"):
        life.setup_monitoring(root, media, bundle.sha512(media / bundle.MANIFEST), docker)
    path = root / ".env.aegis-live.local"
    assert wizard.managed_mode("live", path)
    run = wizard.compose_runner(root, "live", path, docker)
    # Strict TLS verification from the real polling worker, independent of
    # whether an alert index has been created yet.
    probe = ["exec", "-T", "worker", "/app/apps/api/.venv/bin/python", "-c",
             "import socket, ssl; c=ssl.create_default_context(cafile='/run/aegis-ca/wazuh.pem'); "
             "s=socket.create_connection(('wazuh.indexer',9200),timeout=5); "
             "t=c.wrap_socket(s,server_hostname='wazuh.indexer'); t.close()"]
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        try:
            run(probe, timeout=15)
            break
        except subprocess.SubprocessError:
            time.sleep(5)
    else:
        raise RuntimeError("Verified local Wazuh TLS handshake did not become ready.")
    print("PASS real wizard monitoring connection and strict TLS")


def real_update_rollback(root, docker, pw, email, password):
    """Exercise cloned real database/object storage and old image rollback in CI."""
    mode = "live"
    _, old = life.installed(root, mode, docker)
    name = "aegisbridge-live-web:latest"
    old_id = old["images"][name]
    life.execute(root, mode, "stop", docker)
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        # A deterministic label-only change creates a new disposable image without
        # a build network, package downloads, app code changes or user data.
        container = docker.run("create", "--network", "none", old_id).strip()
        try:
            docker.run("commit", "--change", 'LABEL aegisbridge.ci-upgrade="fixture"', container, name)
            new_id = docker.images()[name]
            assert new_id != old_id
            docker.run("image", "save", "--output", str(folder / bundle.ARCHIVE), name)
        finally:
            docker.run("image", "tag", old_id, name)
            docker.run("container", "rm", container)
        archive = folder / bundle.ARCHIVE
        manifest = dict(format=1, platform=old["platform"], configuration=old["configuration"],
                        images={**old["images"], name: new_id},
                        archive_sha512=bundle.sha512(archive), archive_bytes=archive.stat().st_size)
        (folder / bundle.MANIFEST).write_text(json.dumps(manifest))
        upgrade.update(root, folder, bundle.sha512(folder / bundle.MANIFEST), docker)
    record = upgrade.journal(root)
    assert record["generation"]["live"] != record["original"]["live"]
    life.execute(root, mode, "start", docker)
    client = pw.request.new_context(base_url=wizard.URLS[mode])
    try:
        assert client.post("/api/v1/auth/login", data={"email": email, "password": password}).status == 200
    finally:
        client.dispose()
    life.execute(root, mode, "stop", docker)
    upgrade.rollback(root, docker)
    assert wizard.volume_names(root, mode) == record["original"]["live"]
    assert docker.images()[name] == old_id
    life.execute(root, mode, "start", docker)
    client = pw.request.new_context(base_url=wizard.URLS[mode])
    try:
        assert client.post("/api/v1/auth/login", data={"email": email, "password": password}).status == 200
    finally:
        client.dispose()
    upgrade.finish(root, docker)
    # Only the exact disposable fixture copies created above are removed.
    for volume in record["generation"]["live"].values():
        docker.run("volume", "rm", volume)
    print("PASS real offline image update, cloned data and previous generation rollback")


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("AEGIS_WIZARD_DISPOSABLE_CI") != "1":
        raise SystemExit("Only run on explicitly disposable hosted CI.")
    docker = bundle.LocalDocker()
    for mode in wizard.URLS:
        wizard.detect_existing(docker, "aegisbridge-" + mode)
    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp)
        # Build on a disposable connected host. The installation itself is offline.
        ensure_ca_directory(ROOT)
        for mode in wizard.URLS:
            path = wizard.state_env(temp, mode, docker)
            run = wizard.compose_runner(ROOT, mode, path, docker)
            run(["build"], timeout=600)
            run(["pull", "postgres", "valkey", "seaweedfs"], timeout=300)
        cache = temp / "manifest"
        cache.mkdir()
        images = docker.images()
        # Exercise real cached-image verification, not archive transfer (separate smoke).
        manifest = dict(format=1, platform=docker.platform(),
                        images={name: images[name] for name in bundle.IMAGES},
                        configuration=bundle.config_hashes(),
                        archive_sha512="a" * 128, archive_bytes=1)
        (cache / bundle.MANIFEST).write_text(json.dumps(manifest))
        digest = bundle.sha512(cache / bundle.MANIFEST)
        root = temp / "wizard"
        credentials = dict(name="Disposable Operator", organization="Test lab",
                           email="wizard@smoke.example", password=secrets.token_hex(32))
        with sync_playwright() as pw:
            for mode in wizard.URLS:
                try:
                    result = wizard.install(root, mode, cache, digest,
                                            credentials if mode == "live" else None, print, docker)
                    if mode == "live":
                        assert Path(result["recovery"]).stat().st_mode & 0o777 == 0o600
                        email, password = credentials["email"], credentials["password"]
                        # Resume must not replace the local account or recovery key.
                        resumed = wizard.install(root, mode, cache, digest, None, print, docker)
                        assert resumed["recovery"] is None
                    else:
                        email, password = result["email"], result["password"]
                    client = pw.request.new_context(base_url=result["url"])
                    try:
                        response = client.post("/api/v1/auth/login", data={"email": email, "password": password})
                        assert response.status == 200, "Wizard sign-in failed"
                        assert response.json()["email"] == email
                    finally:
                        client.dispose()
                    print("PASS wizard " + mode + " startup and authentication")
                    if mode == "live":
                        real_update_rollback(root, docker, pw, email, password)
                        key = Path(result["recovery"]).read_text().strip()
                        password = secrets.token_hex(32)
                        life.execute(root, mode, "reset", docker,
                                     dict(email=email, password=password, key=key))
                    life.execute(root, mode, "stop", docker)
                    life.execute(root, mode, "backup", docker)
                    media = next((temp / "backups").glob(mode + "-*"))
                    digest2 = bundle.sha512(media / "backup.json")
                    life.execute(root, mode, "uninstall", docker)
                    # Explicit disposable CI only: remove original volumes to model a fresh host.
                    wizard.compose_runner(root, mode, root / (".env.aegis-" + mode + ".local"), docker)(
                        ["down", "--volumes", "--remove-orphans"])
                    restored = temp / ("restored-" + mode)
                    try:
                        life.restore(restored, media, digest2, docker)
                        life.execute(restored, mode, "start", docker)
                        client = pw.request.new_context(base_url=result["url"])
                        try:
                            response = client.post("/api/v1/auth/login", data={"email": email, "password": password})
                            assert response.status == 200, "Restored account sign-in failed"
                        finally:
                            client.dispose()
                        print("PASS wizard " + mode + " backup, restore and authentication")
                        if mode == "live":
                            monitor_restored(restored, docker)
                    finally:
                        restored_env = restored / (".env.aegis-" + mode + ".local")
                        if restored_env.is_file():
                            wizard.compose_runner(restored, mode, restored_env, docker)(["down", "--volumes", "--remove-orphans"])
                        if (restored / "wazuh/offline-images.json").is_file():
                            offline_wazuh.command(docker, restored / "wazuh", "down", "--volumes", "--remove-orphans")
                            docker.run("network", "rm", wazuh.LINK)
                finally:
                    path = root / (".env.aegis-" + mode + ".local")
                    if path.is_file():
                        wizard.compose_runner(root, mode, path, docker)(["down", "--volumes", "--remove-orphans"])


if __name__ == "__main__":
    main()

