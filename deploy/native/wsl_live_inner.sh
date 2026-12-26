#!/bin/bash
# Root only for the namespace/mount boundary, then irrevocably drop privilege.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
directory=$1
mode=$2
ip link set lo up
test "$(ip -o link show | awk -F": " '{print $2}')" = lo
mount --make-rprivate /
# Mask WSL host-drive and interop surfaces within the application namespace.
# Keep only the one generated bridge directory visible under the new /run.
mount --bind "$directory" "$directory"
mount --make-private "$directory"
mkdir -p /tmp
mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs /tmp
mkdir /tmp/aegis-native-relay
mount --bind "$directory" /tmp/aegis-native-relay
mount -t tmpfs -o mode=0755,nosuid,nodev tmpfs /run
if [ "$mode" = reader ]; then
  mkdir /run/aegis-ca
  mount --bind /tmp/aegis-native-relay/reader /run/aegis-ca
  mount -o remount,bind,ro /run/aegis-ca
fi
mkdir -p /mnt
mount -t tmpfs -o mode=0755,nosuid,nodev tmpfs /mnt
if [ -f /init ]; then mount --bind /dev/null /init; fi
# Child processes have no elevated capabilities or Windows environment.
exec setpriv --reuid=10001 --regid=10001 --clear-groups --no-new-privs \
  env -i PATH=/usr/local/bin:/usr/bin:/bin HOME=/home/aegis-native TERM=xterm \
  /bin/bash -c '
    set -euo pipefail
    cd /opt/aegisbridge
    /usr/local/bin/python3.14 -m deploy.native.namespace_bridge ui-inside /tmp/aegis-native-relay &
    bridge=$!
    telemetry=""
    app=""
    cleanup() {
      for pid in "$app" "$bridge" "$telemetry"; do
        if [ -n "$pid" ]; then kill -TERM "$pid" 2>/dev/null || true; fi
      done
      for pid in "$app" "$bridge" "$telemetry"; do
        if [ -n "$pid" ]; then wait "$pid" || true; fi
      done
    }
    trap cleanup EXIT
    args=()
    if [ "$1" = reader ]; then
      /usr/local/bin/python3.14 -m deploy.native.namespace_bridge indexer-inside /tmp/aegis-native-relay &
      telemetry=$!
      for _ in $(seq 1 50); do
        if ss -H -lnt | grep -q "127.0.0.1:9200"; then break; fi
        kill -0 "$telemetry"
        sleep 0.1
      done
      args=(--wazuh-reader /run/aegis-ca/reader.json)
    fi
    if [ "$1" = initial-account ]; then args=(--interactive-account); fi
    exec 9<&0
    /bin/bash deploy/native/guest_launch.sh live "${args[@]}" <&9 &
    app=$!
    trap "exit 130" INT
    trap "exit 143" TERM
    if [ -n "$telemetry" ]; then wait -n "$app" "$bridge" "$telemetry"; else wait -n "$app" "$bridge"; fi
  ' guest "$mode"
