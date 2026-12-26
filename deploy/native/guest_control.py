"""Boot-only, fixed-purpose controls for the NIC-free native appliance."""
import ctypes
import os
import signal
import socket
import stat
import sys
from pathlib import Path

PORT = 8791
REQUEST = b"AEGIS-STOP\n"


def clean_boot_locks(state: Path, uid: int):
    """Only call before launching *any* services in a freshly booted VM.

    A PID written by the previous kernel may now belong to an unrelated
    process. Remove only validated PostgreSQL runtime lock files; WAL and
    all database contents are left for PostgreSQL's own crash recovery.
    """
    if not state.exists():
        return
    for directory in (state, state / "postgres"):
        if not directory.exists():
            return
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077:
            raise ValueError("Unexpected native state directory")
    stale = []
    for path in (state / "postgres/postmaster.pid", state / ".s.PGSQL.15432.lock"):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_nlink != 1:
            raise ValueError("Unexpected PostgreSQL runtime lock")
        lines = path.read_text().splitlines()
        if len(lines) < 4 or not lines[0].isdigit() or lines[1] != str(state / "postgres") or lines[3] != "15432":
            raise ValueError("Unexpected PostgreSQL runtime lock contents")
        stale.append(path)
    for path in stale:
        path.unlink()
    # The Unix socket itself is recreated by PostgreSQL.


def listen():
    with socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM) as server:
        server.bind((socket.VMADDR_CID_ANY, PORT))
        server.listen(2)
        while True:
            client, peer = server.accept()
            with client:
                if peer[0] != socket.VMADDR_CID_HOST:
                    continue
                client.settimeout(3)
                try:
                    if client.makefile("rb").readline(len(REQUEST) + 1) == REQUEST:
                        os.kill(1, signal.SIGTERM)
                        return
                except OSError:
                    continue


def power_off(status):
    os.sync()
    # Best-effort report to the Mac host before poweroff. No network listener.
    try:
        with socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM) as connection:
            connection.settimeout(3)
            connection.connect((socket.VMADDR_CID_HOST, 8792))
            connection.sendall(b"0" if status == 0 else b"1")
            connection.shutdown(socket.SHUT_WR)
            connection.recv(1)
    except OSError:
        pass
    # Linux RB_POWER_OFF; no systemd required. Do not return from PID 1.
    libc = ctypes.CDLL(None, use_errno=True)
    libc.reboot(0x4321FEDC)
    raise OSError(ctypes.get_errno(), "Guest poweroff failed")


if __name__ == "__main__":
    if os.geteuid() != 0 or os.getppid() != 1:
        raise SystemExit("Guest control requires appliance PID 1")
    if sys.argv[1:] == ["listen"]:
        listen()
    elif len(sys.argv) == 3 and sys.argv[1] == "poweroff" and sys.argv[2].isdigit():
        power_off(int(sys.argv[2]))
    elif len(sys.argv) == 2 and sys.argv[1] in ("demo", "live"):
        import pwd
        state = Path("/home/aegis-native") / ("state" if sys.argv[1] == "demo" else "live-state")
        clean_boot_locks(state, pwd.getpwnam("aegis-native").pw_uid)
    else:
        raise SystemExit("Unsupported guest control")
