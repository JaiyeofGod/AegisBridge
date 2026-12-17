"""Real local Docker save/load round trip using only a disposable scratch image."""
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy.local import offline_bundle as bundle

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
