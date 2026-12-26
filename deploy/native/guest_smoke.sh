#!/bin/bash
# Called only in a fresh mount/network namespace with a disposable extracted
# rootfs. No installed account, real logs, or network adapters are passed in.
set -euo pipefail
root=$1
mount --make-rprivate /
# Give the disposable chroot its own root mount before nested unshare.
mount --bind "$root" "$root"
mount --make-private "$root"
mount -t proc proc "$root/proc"
mount --rbind /dev "$root/dev"
mount --make-rslave "$root/dev"
mount -t tmpfs -o mode=1777 tmpfs "$root/dev/shm"
ip link set lo up
# There must be no default route in the native acceptance namespace.
test -z "$(ip route show default)"
test -z "$(ip -6 route show default)"
install -d -m 0700 -o 10001 -g 10001 "$root/home/aegis-native/state"
args=(--state /home/aegis-native/state
 --python /opt/aegisbridge/apps/api/.venv/bin/python
 --postgres-bin /usr/lib/postgresql/18/bin
 --valkey /usr/local/bin/valkey-server --weed /usr/local/bin/weed
 --nginx /usr/sbin/nginx --mime /etc/nginx/mime.types
 --dist /opt/aegisbridge-web --isolated-test-guest)
run_once() {
  chroot --userspec=10001:10001 "$root" /bin/sh -c '
    cd /opt/aegisbridge
    exec /usr/local/bin/python3.14 -m deploy.native.demo "$@"
  ' sh "${args[@]}" &
  runner=$!
  trap 'kill -TERM "$runner" 2>/dev/null || true; wait "$runner" || true' EXIT
  for i in $(seq 1 180); do
    if ! kill -0 "$runner" 2>/dev/null; then
      wait "$runner"; return 1
    fi
    if chroot --userspec=10001:10001 "$root" /bin/sh -c '
       cd /opt/aegisbridge
       /usr/local/bin/python3.14 -c "from deploy.local.verify import verify; verify(\"demo\")"
    ' >/dev/null 2>&1; then
      break
    fi
    sleep 2
  done
  chroot --userspec=10001:10001 "$root" /bin/sh -c '
      cd /opt/aegisbridge
      /usr/local/bin/python3.14 -c "from deploy.local.verify import verify; verify(\"demo\")"
  '
  chroot --userspec=10001:10001 "$root" /bin/sh -c '
      cd /opt/aegisbridge
      /usr/local/bin/python3.14 -c "from deploy.native.smoke_login import verify_login; from pathlib import Path; import sys; verify_login(Path(sys.argv[1]))" "$1"
  ' sh "${args[1]}"
  # Exactly the tested local UI is exposed; no wildcard network listener.
  ss -H -lnt | awk '{print $4}' | grep -Eq '^127\.0\.0\.1:8787$'
  if ss -H -lnt | awk '{print $4}' | grep -Eq '^([*]|0\.0\.0\.0|\[::\]):'; then
    echo "Unexpected wildcard listener" >&2; return 1
  fi
  echo "PASS loopback listener check; stopping native services"
  kill -TERM "$runner"
  wait "$runner"
  echo "PASS native services stopped"
  trap - EXIT
}
run_once
# A second launch exercises restart using the same persistent Demo database.
echo "Restarting the existing native Demo workspace"
run_once

# Preserve the original, restore into a separate candidate, then boot it.
chroot --userspec=10001:10001 "$root" /bin/sh -eu -c '
  cd /opt/aegisbridge
  digest=$(/usr/local/bin/python3.14 -m deploy.native.lifecycle backup /home/aegis-native/state /home/aegis-native/cold-backup --mode demo)
  /usr/local/bin/python3.14 -m deploy.native.lifecycle stage-upgrade /home/aegis-native/cold-backup /home/aegis-native/restored-state --mode demo --sha512 "$digest" --postgres-major 18
'
args[1]=/home/aegis-native/restored-state
run_once
echo "PASS cold native backup, restore and candidate startup"

echo "Preparing isolated Live preview with a synthetic HTTPS indexer"
printf '\n127.0.0.1 postgres valkey seaweedfs wazuh.indexer\n' >> "$root/etc/hosts"
install -d -m 0700 -o 10001 -g 10001 "$root/home/aegis-native/live-state"
install -d -m 0755 "$root/run/aegis-ca"
openssl req -x509 -newkey rsa:2048 -nodes -days 1   -keyout "$root/run/aegis-ca/ci-key.pem" -out "$root/run/aegis-ca/wazuh.pem"   -subj /CN=wazuh.indexer -addext subjectAltName=DNS:wazuh.indexer   -addext basicConstraints=critical,CA:TRUE >/dev/null 2>&1
chmod 0600 "$root/run/aegis-ca/ci-key.pem"
chmod 0644 "$root/run/aegis-ca/wazuh.pem"
python3 - "$root" <<'PY'
import hashlib, json, os, secrets, sys
from pathlib import Path
root = Path(sys.argv[1])
home = root / "home/aegis-native"
for name, content in {
    "ci-account.json": {"email": "native-ci@example.test", "name": "Native CI",
                        "organization": "Disposable CI", "password": secrets.token_hex(24)},
    "ci-reader.json": {"username": "ci-reader", "password": "disposable-only",
        "ca_sha256": hashlib.sha256((root / "run/aegis-ca/wazuh.pem").read_bytes()).hexdigest()},
}.items():
    path = home / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as file:
        json.dump(content, file)
    os.chown(path, 10001, 10001)
PY
chroot "$root" /bin/sh -c 'cd /opt/aegisbridge && exec /usr/local/bin/python3.14 -m deploy.native.indexer_fixture /run/aegis-ca/wazuh.pem /run/aegis-ca/ci-key.pem' &
fixture=$!
trap 'kill -TERM "$fixture" 2>/dev/null || true; wait "$fixture" || true' EXIT
sleep 2
live_args=(--state /home/aegis-native/live-state --mode live
 --python /opt/aegisbridge/apps/api/.venv/bin/python
 --postgres-bin /usr/lib/postgresql/18/bin
 --valkey /usr/local/bin/valkey-server --weed /usr/local/bin/weed
 --nginx /usr/sbin/nginx --mime /etc/nginx/mime.types
 --dist /opt/aegisbridge-web-live --isolated-test-guest
 --wazuh-reader /home/aegis-native/ci-reader.json)
live_once() {
  chroot --userspec=10001:10001 "$root" /bin/sh -c '
    cd /opt/aegisbridge
    exec /usr/local/bin/python3.14 -m deploy.native.demo "$@"
  ' sh "${live_args[@]}" "$@" &
  runner=$!
  trap 'kill -TERM "$runner" "$fixture" 2>/dev/null || true; wait "$runner" || true; wait "$fixture" || true' EXIT
  for i in $(seq 1 180); do
    if ! kill -0 "$runner" 2>/dev/null; then
      wait "$runner"; return 1
    fi
    if chroot --userspec=10001:10001 "$root" /bin/sh -c '
      cd /opt/aegisbridge
      /usr/local/bin/python3.14 -c "from deploy.local.verify import verify; verify(\"live\")"
    ' >/dev/null 2>&1; then break; fi
    sleep 2
  done
  smoke_args=()
  if [ "$#" = 0 ]; then smoke_args=(--recover); fi
  chroot --userspec=10001:10001 "$root" /bin/sh -c '
    cd /opt/aegisbridge
    /usr/local/bin/python3.14 -c "from deploy.local.verify import verify; verify(\"live\")" &&
    /usr/local/bin/python3.14 -m deploy.native.live_smoke "$@"
  ' sh "${smoke_args[@]}"
  if ss -H -lnt | awk '{print $4}' | grep -Eq '^([*]|0\.0\.0\.0|\[::\]):'; then
    echo "Unexpected wildcard listener" >&2; return 1
  fi
  kill -TERM "$runner"
  wait "$runner"
  trap 'kill -TERM "$fixture" 2>/dev/null || true; wait "$fixture" || true' EXIT
}
live_once --account-file /home/aegis-native/ci-account.json
live_once
kill -TERM "$fixture"
wait "$fixture" || true
trap - EXIT

echo "Verify WSL-style fixed UI bridge in a nested disconnected namespace"
chroot "$root" /bin/bash /opt/aegisbridge/deploy/native/wsl_live.sh restart &
runner=$!
trap 'kill -TERM "$runner" 2>/dev/null || true; wait "$runner" || true' EXIT
for i in $(seq 1 180); do
    if ! kill -0 "$runner" 2>/dev/null; then wait "$runner"; exit 1; fi
    if chroot "$root" /bin/sh -c 'cd /opt/aegisbridge && /usr/local/bin/python3.14 -c "from deploy.local.verify import verify; verify(\"live\")"' >/dev/null 2>&1; then
        break
    fi
    sleep 2
done
chroot "$root" /bin/sh -c 'cd /opt/aegisbridge && /usr/local/bin/python3.14 -c "from deploy.local.verify import verify; verify(\"live\")"'
# The UI is forwarded, but the app's DB, storage and broker remain in the
# inner loopback namespace and must not listen in the outer namespace.
if ss -H -lnt | awk '{print $4}' | grep -Eq ':(15432|16379|8333|18000)$'; then
    echo "Unexpected private service outside app namespace" >&2; exit 1
fi
kill -TERM "$runner"
wait "$runner" || test "$?" = 143
trap - EXIT
echo "PASS nested Live UI bridge and isolation"

echo "Verify private reader media and WSL-style TLS telemetry relay"
chroot "$root" /bin/sh -c 'cd /opt/aegisbridge && exec /usr/local/bin/python3.14 -m deploy.native.indexer_fixture /run/aegis-ca/wazuh.pem /run/aegis-ca/ci-key.pem relay' &
fixture=$!
trap 'kill -TERM "$fixture" 2>/dev/null || true; wait "$fixture" || true' EXIT
sleep 1
chroot "$root" /usr/local/bin/python3.14 - > "$root/run/ci-reader-media" <<'PYMEDIA'
import sys, hashlib
from pathlib import Path
sys.path.insert(0, "/opt/aegisbridge")
from deploy.native.reader_media import encode
ca=Path("/run/aegis-ca/wazuh.pem").read_bytes()
sys.stdout.buffer.write(encode(dict(username="aegis_native_"+"a"*24,password="disposable-reader-only",ca_sha256=hashlib.sha256(ca).hexdigest(),indexer_host="wazuh.indexer"),ca))
PYMEDIA
chmod 0600 "$root/run/ci-reader-media"
chroot "$root" /bin/bash /opt/aegisbridge/deploy/native/wsl_live.sh reader 127.0.0.1 < "$root/run/ci-reader-media" &
runner=$!
trap 'kill -TERM "$runner" "$fixture" 2>/dev/null || true; wait "$runner" || true; wait "$fixture" || true' EXIT
for i in $(seq 1 180); do
    if ! kill -0 "$runner" 2>/dev/null; then wait "$runner"; exit 1; fi
    if chroot "$root" /bin/sh -c 'cd /opt/aegisbridge && /usr/local/bin/python3.14 -c "from deploy.local.verify import verify; verify(\"live\")"' >/dev/null 2>&1; then
        break
    fi
    sleep 2
done
chroot "$root" /bin/sh -c 'cd /opt/aegisbridge && /usr/local/bin/python3.14 -c "from deploy.local.verify import verify; verify(\"live\")"'
kill -TERM "$runner"
wait "$runner" || test "$?" = 143
kill -TERM "$fixture"
wait "$fixture" || true
trap - EXIT
echo "PASS isolated TLS reader relay with restricted reader validation"
