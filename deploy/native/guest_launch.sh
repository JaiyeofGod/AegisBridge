#!/bin/bash
# Run within a dedicated prepared Linux guest, not on the host.
set -euo pipefail
mode="${1:-demo}"
shift || true
case "$mode" in
  demo) dist=/opt/aegisbridge-web; state=/home/aegis-native/state ;;
  live) dist=/opt/aegisbridge-web-live; state=/home/aegis-native/live-state ;;
  *) echo "Unsupported native mode" >&2; exit 2 ;;
esac
cd /opt/aegisbridge
exec /usr/local/bin/python3.14 -m deploy.native.demo --mode "$mode" \
  --isolated-test-guest --state "$state" --dist "$dist" \
  --python /opt/aegisbridge/apps/api/.venv/bin/python \
  --postgres-bin /usr/lib/postgresql/18/bin --valkey /usr/local/bin/valkey-server \
  --weed /usr/local/bin/weed --nginx /usr/sbin/nginx --mime /etc/nginx/mime.types "$@"
