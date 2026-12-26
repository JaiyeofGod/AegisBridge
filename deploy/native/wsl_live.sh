#!/bin/bash
# Fixed entrypoint inside the dedicated imported WSL distribution.
# No host/global WSL setting is modified; the application namespace gets only lo.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
cd /opt/aegisbridge
test "$(id -u)" = 0
cmp /etc/wsl.conf deploy/native/wsl.conf
mode="${1:-restart}"
case "$mode" in
  restart|initial-account) test "$#" -le 1 ;;
  reader) test "$#" = 2 ;;
  *) exit 2 ;;
esac
if ! grep -qxF '127.0.0.1 postgres valkey seaweedfs wazuh.indexer' /etc/hosts; then
    test ! -L /etc/hosts
    printf '\n127.0.0.1 postgres valkey seaweedfs wazuh.indexer\n' >> /etc/hosts
fi
directory=$(mktemp -d /run/aegis-native-ui.XXXXXXXX)
chmod 0711 "$directory"
install -d -m 0700 -o 10001 -g 10001 "$directory/ui"
outside=
inside=
indexer=
cleanup() {
  if [ -n "$inside" ]; then
    # Ask the inner PID-namespace init to stop children cleanly before
    # terminating the unshare supervisor. No process outside this run is targeted.
    children=$(cat "/proc/$inside/task/$inside/children" 2>/dev/null || true)
    for child in $children; do
      case "$child" in *[!0-9]*|"") ;; *) kill -TERM "$child" 2>/dev/null || true ;; esac
    done
    for _ in $(seq 1 40); do kill -0 "$inside" 2>/dev/null || break; sleep 0.5; done
    kill -TERM "$inside" 2>/dev/null || true
    wait "$inside" || true
  fi
  if [ -n "$indexer" ]; then kill -TERM "$indexer" 2>/dev/null || true; wait "$indexer" || true; fi
  if [ -n "$outside" ]; then kill -TERM "$outside" 2>/dev/null || true; wait "$outside" || true; fi
  # Remove only generated socket, never guest data. No recursive cleanup.
  rm -f -- "$directory/ui/socket" "$directory/indexer.sock" "$directory/reader/reader.json" "$directory/reader/wazuh.pem"
  if [ -d "$directory/reader" ]; then rmdir "$directory/reader"; fi
  rmdir "$directory/ui" "$directory" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
if [ "$mode" = reader ]; then
  /usr/local/bin/python3.14 -m deploy.native.reader_media stdin "$directory/reader"
  /usr/local/bin/python3.14 -m deploy.native.namespace_bridge indexer-outside "$directory" --address "$2" &
  indexer=$!
  for _ in $(seq 1 50); do
    test -S "$directory/indexer.sock" && break
    kill -0 "$indexer"
    sleep 0.1
  done
  test -S "$directory/indexer.sock"
fi
/usr/local/bin/python3.14 -m deploy.native.namespace_bridge ui-outside "$directory" &
outside=$!
# Preserve the terminal for interactive account setup even though the
# namespace supervisor is started asynchronously.
exec 9<&0
unshare --mount --net --pid --ipc --uts --fork --kill-child=TERM --mount-proc \
    /bin/bash /opt/aegisbridge/deploy/native/wsl_live_inner.sh "$directory" "$mode" <&9 &
inside=$!
if [ -n "$indexer" ]; then wait -n "$inside" "$outside" "$indexer"; else wait -n "$inside" "$outside"; fi
