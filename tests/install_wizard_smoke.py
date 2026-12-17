"""Test actual offline wizard startup using cached, verified images in disposable CI."""
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from deploy.local import install_wizard as wizard, offline_bundle as bundle, workspace_lifecycle as life
from deploy.local.wazuh import ensure_ca_directory
from playwright.sync_api import sync_playwright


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
                    finally:
                        restored_env = restored / (".env.aegis-" + mode + ".local")
                        if restored_env.is_file():
                            wizard.compose_runner(restored, mode, restored_env, docker)(["down", "--volumes", "--remove-orphans"])
                finally:
                    path = root / (".env.aegis-" + mode + ".local")
                    if path.is_file():
                        wizard.compose_runner(root, mode, path, docker)(["down", "--volumes", "--remove-orphans"])


if __name__ == "__main__":
    main()
