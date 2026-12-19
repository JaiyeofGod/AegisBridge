"""Read-only local install prerequisite checks with actionable failure messages."""
import json
import shutil
import tempfile
from pathlib import Path

from deploy.local import offline_bundle as bundle

GIB = 1024 ** 3


def check(docker, manifest, staging=None):
    """Probe the selected daemon and host staging disk before modifying state.

    The host disk is not necessarily Docker's VM disk. Never imply that its
    free space verifies container-engine disk capacity.
    """
    if docker.platform() != manifest["platform"]:
        raise ValueError("The release requires a different local container architecture.")
    docker.run("compose", "version")
    info = json.loads(docker.run("info", "--format", "{{json .}}"))
    cpu, memory = info.get("NCPU"), info.get("MemTotal")
    if type(cpu) is not int or cpu < 2 or type(memory) is not int or memory < 2 * GIB:
        raise ValueError("Allocate at least two CPUs and 2 GiB RAM to the local Docker engine before setup.")
    existing = docker.images()
    if any(name in existing and existing[name] != value for name, value in manifest["images"].items()):
        raise ValueError("Existing image tags differ. Use a verified upgrade; no overwrite attempted.")
    cached = all(existing.get(name) == value for name, value in manifest["images"].items())
    if cached:
        docker.verify_images(manifest["images"], manifest["platform"])
    else:
        free = shutil.disk_usage(Path(staging or tempfile.gettempdir())).free
        if free < manifest["archive_bytes"] + GIB:
            raise ValueError("Insufficient host staging space. Free the image archive size plus 1 GiB before retrying.")
    return {"cpu": cpu, "memory_gib": round(memory / GIB, 1), "cached": cached}
