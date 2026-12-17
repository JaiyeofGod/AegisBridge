"""Real local Docker save/load round trip using only a disposable scratch image."""
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy.local import offline_bundle as bundle
from start import verify_offline_config

tag = "aegisbridge-offline-ci:" + uuid.uuid4().hex
docker = bundle.LocalDocker()
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    (root / "Dockerfile").write_text("FROM scratch\nCOPY fixture /fixture\n")
    (root / "fixture").write_text("disposable image fixture")
    try:
        docker.run("build", "--network", "none", "-t", tag, str(root))
        identity = docker.images()[tag]
        with patch.object(bundle, "IMAGES", (tag,)):
            digest = bundle.export_bundle(root / "bundle", docker)
            docker.run("image", "rm", tag)
            assert tag not in docker.images()
            bundle.import_bundle(root / "bundle", digest, docker)
            assert docker.images()[tag] == identity
        print("PASS verified offline image transfer / real disposable Docker archive")
    finally:
        if tag in docker.images():
            docker.run("image", "rm", tag)

# Resolve both real Compose definitions, without creating services or exposing secrets.
with tempfile.TemporaryDirectory() as temp:
    envfile = Path(temp) / "disposable.env"
    for mode in ("demo", "live"):
        prefix = mode.upper()
        values = {key: "disposable" for key in ("DB", "STORAGE", "SESSION", "ADMIN")}
        envfile.write_text("".join(f"{prefix}_{key}={value}\n" for key, value in values.items()))
        config = bundle.ROOT / "deploy/local" / ("live.yaml" if mode == "live" else "compose.yaml")
        def compose(parts, **kwargs):
            return SimpleNamespace(stdout=docker.run(
                "compose", "--project-name", "aegis-offline-ci", "--env-file",
                str(envfile), "-f", str(config), *parts))
        verify_offline_config(mode, compose, docker, False)
        if mode == "live":
            with envfile.open("a") as file:
                file.write('LIVE_FEEDS="true"\n')
            try:
                verify_offline_config(mode, compose, docker, False)
            except SystemExit as error:
                assert "Offline startup refused" in str(error)
            else:
                raise AssertionError("Quoted online feed flag accepted")
    print("PASS effective offline Compose configuration and quoted feed rejection")
