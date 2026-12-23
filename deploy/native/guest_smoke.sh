#!/bin/bash
# Called only in a fresh mount/network namespace with a disposable extracted
# rootfs. No installed account, real logs, or network adapters are passed in.
set -euo pipefail
root=$1
mount --make-rprivate /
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
      /usr/local/bin/python3.14 -m deploy.native.smoke_login
  '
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
