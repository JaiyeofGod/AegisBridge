"""Verify real vendor package bytes without installing or enrolling an agent."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy.local.agent import download_package, package_names

system = {"linux": "Linux", "macos": "Darwin"}[sys.argv[1]]
for architecture in ("amd64", "arm64"):
    for name in package_names(system, architecture):
        with tempfile.TemporaryDirectory() as directory:
            download_package(Path(directory), name)
            print(f"PASS verified official {name}")
