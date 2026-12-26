"""Linux foreground native service supervisor; no shell, no Docker, no global services."""
from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Callable


class ServiceFailure(RuntimeError):
    pass


class Supervisor:
    """Own only processes we create, and stop them in reverse dependency order."""

    def __init__(self, log_dir: Path):
        self.log_dir = log_dir
        self.processes: list[tuple[str, subprocess.Popen]] = []
        self.stopping = False

    def start(self, name: str, argv: list[str], env: dict[str, str], cwd: Path):
        if self.stopping or any(n == name for n, _ in self.processes):
            raise ServiceFailure("Invalid service start")
        if not Path(argv[0]).is_absolute():
            raise ServiceFailure("Service executable must be absolute")
        if not name.isidentifier():
            raise ServiceFailure("Invalid service name")
        fd = os.open(self.log_dir / (name + ".log"),
                     os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "ab", buffering=0) as log:
            p = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                                 stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        self.processes.append((name, p))
        return p

    def check(self):
        for name, process in self.processes:
            if process.poll() is not None:
                raise ServiceFailure(f"{name} exited; inspect its private log")

    def wait_ready(self, probe: Callable[[], bool], timeout: float = 90, label: str = "service"):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.check()
            if self.stopping:
                raise ServiceFailure("Startup interrupted")
            if probe():
                self.check()
                return
            time.sleep(0.2)
        raise ServiceFailure(f"Native {label} readiness timed out; inspect its private log")

    def monitor(self):
        while not self.stopping:
            self.check()
            time.sleep(0.5)

    def stop(self):
        self.stopping = True
        for name, process in reversed(self.processes):
            if process.poll() is None:
                try:
                    if name == "postgres":
                        # Fast shutdown rejects new work and checkpoints cleanly.
                        process.send_signal(signal.SIGINT)
                    else:
                        os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            try:
                process.wait(timeout=60 if name == "postgres" else 15)
            except subprocess.TimeoutExpired:
                if name == "postgres":
                    print("PostgreSQL is still shutting down; waiting to protect data.", flush=True)
                    process.wait()
                    continue
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=5)
        self.processes.clear()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.stop()
