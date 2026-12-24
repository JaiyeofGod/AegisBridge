"""Launch the installed Windows WSL preview using the unprivileged guest user."""
import os
from pathlib import Path
from deploy.native.wsl import launch_demo

if __name__ == "__main__":
    launch_demo(Path(os.environ["SystemRoot"]) / "System32/wsl.exe")
