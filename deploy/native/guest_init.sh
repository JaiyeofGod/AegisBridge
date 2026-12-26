#!/bin/bash
# PID 1 for the offline, bootable appliance. No NIC or remote shell.
set -euo pipefail
mountpoint -q /proc || mount -t proc proc /proc
mountpoint -q /sys || mount -t sysfs sysfs /sys
mountpoint -q /dev || mount -t devtmpfs devtmpfs /dev
mkdir -p /dev/shm /run
mountpoint -q /dev/shm || mount -t tmpfs tmpfs /dev/shm -o mode=1777
mountpoint -q /run || mount -t tmpfs tmpfs /run
ip link set lo up
test "$(ls /sys/class/net)" = lo
mode=demo
account=()
reader=()
demo_credentials=()
for option in $(cat /proc/cmdline); do
    case "$option" in
        aegis.mode=demo) mode=demo ;;
        aegis.mode=live) mode=live ;;
        aegis.account=interactive) account=(--interactive-account) ;;
        aegis.reader=media) reader=(--wazuh-reader /run/aegis-ca/reader.json) ;;
        aegis.demo-credentials=show) demo_credentials=(--show-demo-credentials) ;;
        aegis.mode=*|aegis.account=*|aegis.reader=*|aegis.demo-credentials=*) exit 2 ;;
    esac
done
if [ "$mode" = demo ] && { [ "${#account[@]}" -ne 0 ] || [ "${#reader[@]}" -ne 0 ]; }; then exit 2; fi
if [ "$mode" != demo ] && [ "${#demo_credentials[@]}" -ne 0 ]; then exit 2; fi
# The Docker export omits Docker's generated hosts file.
if ! grep -qxF '127.0.0.1 postgres valkey seaweedfs wazuh.indexer' /etc/hosts; then
    printf '\n127.0.0.1 postgres valkey seaweedfs wazuh.indexer\n' >> /etc/hosts
fi
cd /opt/aegisbridge
# The Apple Virtio socket transport is optional on Linux QEMU test boots.
modprobe vmw_vsock_virtio_transport 2>/dev/null || true
if [ -e /dev/vsock ]; then
    /usr/sbin/runuser -u aegis-native -- /usr/local/bin/python3.14 -m deploy.native.vsock_proxy "$mode" &
fi
if [ "${#reader[@]}" -ne 0 ]; then
    test -e /dev/vsock
    /usr/local/bin/python3.14 -m deploy.native.reader_media disk /run/aegis-ca
    /usr/sbin/runuser -u aegis-native -- /usr/local/bin/python3.14 -m deploy.native.vsock_proxy indexer &
    bridge=$!
    for _ in $(seq 1 50); do
        ss -H -lnt | grep -q '127.0.0.1:9200' && break
        kill -0 "$bridge"
        sleep 0.2
    done
fi
exec /usr/sbin/runuser -u aegis-native -- /bin/bash deploy/native/guest_launch.sh "$mode" "${account[@]}" "${reader[@]}" "${demo_credentials[@]}"
