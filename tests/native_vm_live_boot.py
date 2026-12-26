"""Boot a disposable QEMU snapshot and exercise the actual local Live console."""
import os
from pathlib import Path
import secrets
import selectors
import subprocess
import sys
import time


def main():
    arch, folder = sys.argv[1:]
    vm = Path(folder)
    if arch == "amd64":
        binary, machine, console = "qemu-system-x86_64", [], "ttyS0"
    elif arch == "arm64":
        binary, machine, console = "qemu-system-aarch64", ["-machine", "virt", "-cpu", "cortex-a72"], "ttyAMA0"
    else:
        raise ValueError("Unexpected architecture")
    password = "Ci-" + secrets.token_hex(20) + "!"
    expected = [(b"Email: ", "native-vm-ci@example.test"), (b"Name: ", "Disposable CI"),
                (b"Workspace: ", "Native Live"), (b"Administrator password: ", password),
                (b"Confirm password: ", password)]
    process = subprocess.Popen([binary, *machine, "-m", "4096", "-smp", "2", "-nographic",
        "-nic", "none", "-no-reboot", "-snapshot", "-kernel", str(vm / "kernel"),
        "-initrd", str(vm / "initrd"), "-drive", f"file={vm / 'disk.raw'},format=raw,if=virtio",
        "-append", f"root=/dev/vda rw console={console} init=/opt/aegisbridge/deploy/native/guest_init.sh "
                   "aegis.mode=live aegis.account=interactive"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    transcript = bytearray()
    prompts = 0
    limit = time.monotonic() + 900
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            cursor = 0
            while time.monotonic() < limit:
                if process.poll() is not None:
                    raise RuntimeError("VM stopped before readiness")
                if not selector.select(timeout=2):
                    continue
                block = os.read(process.stdout.fileno(), 8192)
                if not block:
                    raise RuntimeError("VM console closed")
                transcript.extend(block)
                if len(transcript) > 8 * 1024 * 1024:
                    raise RuntimeError("Unexpected VM console output")
                if prompts < len(expected):
                    marker, answer = expected[prompts]
                    found = transcript.find(marker, cursor)
                    if found >= 0:
                        cursor = found + len(marker)
                        process.stdin.write(answer.encode() + b"\n")
                        process.stdin.flush()
                        prompts += 1
                if b"Native live preview ready" in transcript:
                    if prompts != len(expected) or password.encode() in transcript:
                        raise RuntimeError("Account prompt did not stay private")
                    print("PASS offline Live VM boot and private interactive account setup")
                    return
            raise RuntimeError("Live guest boot timed out")
    except Exception:
        # Never print even synthetic password bytes, even on an error.
        print(bytes(transcript[-12000:]).replace(password.encode(), b"[redacted]").decode(errors="replace"))
        raise
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


if __name__ == "__main__":
    main()
