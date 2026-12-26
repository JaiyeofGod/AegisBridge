"""Explicit, one-shot Demo password delivery to the local VM host.

No network listener, HTTP endpoint, logging, or persistent host credential copy.
Only the generated Demo administrator password crosses the fixed virtio lane.
"""
import re
import socket

PORT = 8790


def deliver(password: str):
    if not isinstance(password, str) or not re.fullmatch(r"[0-9a-f]{64}", password):
        raise ValueError("Invalid Demo credential format")
    with socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM) as connection:
        connection.settimeout(10)
        connection.connect((socket.VMADDR_CID_HOST, PORT))
        connection.sendall(password.encode("ascii"))
        connection.shutdown(socket.SHUT_WR)
        if connection.recv(1) != b"\x01":
            raise OSError("Host did not acknowledge private credential display")
