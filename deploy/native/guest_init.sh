#!/bin/bash
# PID 1 for the offline, bootable Demo VM. No NIC or remote shell.
set -euo pipefail
mountpoint -q /proc || mount -t proc proc /proc
mountpoint -q /sys || mount -t sysfs sysfs /sys
mountpoint -q /dev || mount -t devtmpfs devtmpfs /dev
mkdir -p /dev/shm /run
mountpoint -q /dev/shm || mount -t tmpfs tmpfs /dev/shm -o mode=1777
mountpoint -q /run || mount -t tmpfs tmpfs /run
ip link set lo up
test "$(ls /sys/class/net)" = lo
cd /opt/aegisbridge
# The Apple Virtio socket transport is optional on Linux QEMU test boots.
modprobe vmw_vsock_virtio_transport 2>/dev/null || true
if [ -e /dev/vsock ]; then
    /usr/sbin/runuser -u aegis-native -- /usr/local/bin/python3.14 -m deploy.native.vsock_proxy &
fi
exec /usr/sbin/runuser -u aegis-native -- /bin/bash deploy/native/guest_launch.sh demo
