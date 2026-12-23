"""Offline authenticated encryption for already-created cold backup directories.

OpenSSL CMS AES-256-GCM with RSA-OAEP recipient certificates, never custom
cryptography. Restore extracts only authenticated bytes to a fresh private
directory; the existing application/Wazuh restore engines remain separate.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

from deploy.local import offline_bundle as bundle, release_media

CAP = 64 * 1024**3
APP = "backup.json"
WAZUH = "wazuh-backup.json"
AUTH_ENVELOPED_PREFIX = bytes.fromhex("3080060b2a864886f70d0109100117a080")


def cert_pin(cert):
    der = subprocess.check_output(["openssl", "x509", "-in", str(cert), "-outform", "DER"], timeout=30)
    return hashlib.sha256(der).hexdigest()


def assert_pin(cert, pin):
    if not re.fullmatch(r"[0-9a-f]{64}", pin) or cert_pin(cert) != pin:
        raise ValueError("Recipient certificate fingerprint mismatch.")


def allowed(name):
    return name in (APP, WAZUH, "workspace.env", "db.tar", "objects.tar", "retired.json", "stack.tar") or bool(
        re.fullmatch(r"recovery/recovery-[0-9a-f]+\.txt", name) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,100}\.tar", name))


def catalog(folder, digest):
    if not folder.is_dir() or folder.is_symlink() or getattr(folder, "is_junction", lambda: False)():
        raise ValueError("Private backup directory required.")
    names = [n for n in (APP, WAZUH) if (folder / n).is_file()]
    if len(names) != 1 or not bundle.DIGEST.fullmatch(digest):
        raise ValueError("Independent backup catalog digest required.")
    name = names[0]
    path = release_media.regular(folder, name)
    with path.open("rb") as stream:
        raw = stream.read(bundle.MAX_MANIFEST + 1)
    if len(raw) > bundle.MAX_MANIFEST or hashlib.sha512(raw).hexdigest() != digest:
        raise ValueError("Backup catalog integrity failed.")
    data = json.loads(raw)
    files = data["files"]
    if not isinstance(files, dict) or not 1 <= len(files) <= 98 or any(
        not isinstance(n, str) or not allowed(n) or n in (APP, WAZUH) or not isinstance(d, str) or not bundle.DIGEST.fullmatch(d)
        for n, d in files.items()
    ):
        raise ValueError("Invalid backup file catalog.")
    if name == APP:
        if data.get("format") != 1 or data.get("mode") not in ("live", "demo") or not {"workspace.env", "db.tar", "objects.tar"} <= set(files):
            raise ValueError("Invalid application backup.")
        if any(n not in ("workspace.env", "db.tar", "objects.tar") and not re.fullmatch(r"recovery/recovery-[0-9a-f]+\.txt", n) for n in files):
            raise ValueError("Invalid application backup component.")
        if (data["mode"] == "live") != any(n.startswith("recovery/") for n in files):
            raise ValueError("Recovery file scope mismatch.")
    else:
        from deploy.local import wazuh_backup
        wazuh_backup.verify(folder, digest)
    expected = set(files) | {name}
    actual = set()
    for base, dirs, entries in os.walk(folder, followlinks=False):
        for entry in dirs + entries:
            p = Path(base) / entry
            rel = p.relative_to(folder).as_posix()
            if p.is_symlink() or getattr(p, "is_junction", lambda: False)():
                raise ValueError("Linked backup content refused.")
            if entry in dirs:
                if rel != "recovery" or not any(n.startswith("recovery/") for n in files):
                    raise ValueError("Unexpected backup directory.")
            elif not p.is_file() or rel not in expected:
                raise ValueError("Unexpected backup file.")
            else:
                actual.add(rel)
    if actual != expected:
        raise ValueError("Incomplete backup.")
    for filename, checksum in files.items():
        if bundle.sha512(release_media.regular(folder, *filename.split("/"))) != checksum:
            raise ValueError("Backup component digest mismatch.")
    return sorted(expected)


def seal(folder, destination, digest, cert, pin, cap=CAP):
    folder, destination, cert = Path(folder), Path(destination), Path(cert)
    assert_pin(cert, pin)
    names = catalog(folder, digest)
    if destination.resolve().is_relative_to(folder.resolve()) or destination.exists() or destination.is_symlink():
        raise ValueError("Choose a new encrypted file outside the backup directory.")
    if sum((folder / n).stat().st_size for n in names) + len(names) * 1024 + 10240 > cap:
        raise ValueError("Backup exceeds the selected byte limit.")
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            with subprocess.Popen(["openssl", "cms", "-encrypt", "-aes-256-gcm", "-binary", "-stream",
                                   "-outform", "DER", "-recip", str(cert), "-keyopt", "rsa_padding_mode:oaep",
                                   "-keyopt", "rsa_oaep_md:sha256"], stdin=subprocess.PIPE, stdout=out) as proc:
                try:
                    with tarfile.open(fileobj=proc.stdin, mode="w|", format=tarfile.USTAR_FORMAT) as archive:
                        for name in names:
                            path = release_media.regular(folder, *name.split("/"))
                            info = tarfile.TarInfo(name)
                            info.size = path.stat().st_size
                            info.mode = 0o600
                            with path.open("rb") as incoming:
                                archive.addfile(info, incoming)
                    proc.stdin.close()
                    if proc.wait(timeout=1800):
                        raise ValueError("Encryption failed.")
                except BaseException:
                    proc.kill()
                    raise
        if destination.stat().st_size > cap + 1024 * 1024:
            raise ValueError("Encrypted envelope exceeds limit.")
        catalog(folder, digest)  # refuse an observed backup change during export
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def open_backup(source, destination, digest, cert, pin, key, cap=CAP):
    source, destination, cert, key = map(Path, (source, destination, cert, key))
    assert_pin(cert, pin)
    if source.is_symlink() or not source.is_file() or source.stat().st_size > cap + 1024 * 1024:
        raise ValueError("Invalid encrypted backup or size limit.")
    with source.open("rb") as stream:
        if stream.read(len(AUTH_ENVELOPED_PREFIX)) != AUTH_ENVELOPED_PREFIX:
            raise ValueError("Expected streaming CMS authenticated envelope.")
    if destination.exists() or destination.is_symlink():
        raise ValueError("Fresh private destination required.")
    # Stage plaintext only in a private directory on the selected local volume.
    # No archive parsing or publication until OpenSSL has verified its GCM tag.
    with tempfile.TemporaryDirectory(prefix=".aegis-unseal-", dir=destination.parent) as temp:
        stage = Path(temp)
        tar = stage / "payload.tar"
        with tar.open("xb") as out, subprocess.Popen(
            ["openssl", "cms", "-decrypt", "-binary", "-inform", "DER", "-in", str(source),
             "-recip", str(cert), "-inkey", str(key)], stdout=subprocess.PIPE
        ) as proc:
            try:
                total = 0
                while chunk := proc.stdout.read(1024 * 1024):
                    total += len(chunk)
                    if total > cap:
                        raise ValueError("Decrypted archive exceeds limit.")
                    out.write(chunk)
                if proc.wait(timeout=1800):
                    raise ValueError("Encrypted backup authentication failed.")
            except BaseException:
                proc.kill()
                raise
        unpack = stage / "verified"
        unpack.mkdir(mode=0o700)
        seen, total = set(), 0
        with tarfile.open(tar, "r:") as archive:
            for member in archive:
                name = member.name
                if not member.isfile() or not allowed(name) or name in seen or len(seen) >= 99 or member.size < 0:
                    raise ValueError("Invalid encrypted backup archive member.")
                seen.add(name)
                total += member.size
                if total > cap:
                    raise ValueError("Backup exceeds limit.")
                path = unpack / name
                path.parent.mkdir(mode=0o700, exist_ok=True)
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as out, archive.extractfile(member) as incoming:
                    shutil.copyfileobj(incoming, out, length=1024 * 1024)
        catalog(unpack, digest)
        # os.rename would replace directories on POSIX; reserve destination first.
        destination.mkdir(mode=0o700)
        try:
            for path in unpack.iterdir():
                path.rename(destination / path.name)
        except BaseException:
            shutil.rmtree(destination)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    fingerprint = sub.add_parser("fingerprint")
    fingerprint.add_argument("certificate", type=Path)
    for action in ("seal", "open"):
        cmd = sub.add_parser(action)
        cmd.add_argument("source", type=Path)
        cmd.add_argument("destination", type=Path)
        cmd.add_argument("--sha512", required=True)
        cmd.add_argument("--certificate", type=Path, required=True)
        cmd.add_argument("--fingerprint", required=True)
        cmd.add_argument("--max-bytes", type=int, default=CAP)
        if action == "open":
            cmd.add_argument("--private-key", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == "fingerprint":
            print(cert_pin(args.certificate))
            return
        if args.max_bytes < 10240:
            raise ValueError("Invalid size limit.")
        common = (args.source, args.destination, args.sha512, args.certificate, args.fingerprint)
        if args.action == "seal":
            seal(*common, cap=args.max_bytes)
        else:
            open_backup(*common, args.private_key, cap=args.max_bytes)
        print("Verified local backup envelope operation complete. Keep trust digests private and separate.")
    except (OSError, ValueError, TypeError, KeyError, tarfile.TarError, subprocess.SubprocessError):
        parser.exit(1, "Backup encryption or authentication failed; no restore was attempted.\n")


if __name__ == "__main__":
    main()
