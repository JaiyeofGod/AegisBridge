"""Exercise real offline Wazuh on disposable Linux CI, never on a user host."""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy.local import offline_wazuh as offline, offline_bundle as bundle, wazuh, enrollment


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("AEGIS_WAZUH_DISPOSABLE_CI") != "1":
        raise SystemExit("Disposable hosted CI only.")
    docker = bundle.LocalDocker()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        checkout, media, home = root / "source", root / "media", root / "wazuh"
        # Connected build-stage dependency acquisition, not target installation.
        subprocess.run(["git", "clone", "--depth", "1", "--branch", "v" + wazuh.VERSION,
                        wazuh.UPSTREAM, str(checkout)], check=True)
        files = offline.get_source(checkout)
        for name in offline.IMAGES:
            docker.run("pull", name)
        for name, raw in files.items():
            file = media / "wazuh-source" / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(raw)
        images = docker.images()
        manifest = dict(format=1, platform=docker.platform(),
                        images={name: images[name] for name in offline.IMAGES},
                        configuration=offline.hashes(files), archive_sha512="a"*128, archive_bytes=1)
        (media / bundle.MANIFEST).write_text(json.dumps(manifest))
        # Existing archive transfer smoke exercises actual save/load. Here verify
        # the real cached images and exercise disconnected certificate generation.
        digest = bundle.sha512(media / bundle.MANIFEST)
        with patch.object(wazuh, "HOME", home), patch.object(wazuh, "preflight"):
            try:
                offline.prepare(media, digest, docker)
                offline.start(docker)
                deadline = time.monotonic() + 420
                while time.monotonic() < deadline:
                    try:
                        wazuh.check_enrollment_daemon(home)
                        break
                    except (ValueError, subprocess.SubprocessError):
                        time.sleep(5)
                else:
                    raise RuntimeError("Offline Wazuh manager did not become ready.")
                key = enrollment.register("offline-ci", approved=True)
                assert enrollment.decode_key(key.read_text().strip())[1] == "offline-ci"
                # Confirm the listener is present without publishing enrollment/API/indexer.
                config = json.loads(offline.command(docker, home, "config", "--format", "json"))
                assert config["networks"]["default"]["internal"] is True
                print("PASS offline Wazuh certificates, isolated startup and local disposable registration")
            finally:
                if home.is_dir():
                    offline.command(docker, home, "down", "--volumes", "--remove-orphans")
                if wazuh.LINK in docker.run("network", "ls", "--format", "{{.Name}}").splitlines():
                    docker.run("network", "rm", wazuh.LINK)


if __name__ == "__main__":
    main()
