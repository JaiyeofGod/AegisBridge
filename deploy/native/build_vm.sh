#!/bin/bash
# Run on a disposable Linux build runner, never on user endpoint.
set -euo pipefail
out=$1
test ! -e "$out"
mkdir -m 0700 "$out"
docker build --target vm -f deploy/native/Runtime.Dockerfile -t aegis-native-vm-build .
id=$(docker create aegis-native-vm-build)
trap 'docker rm "$id" >/dev/null' EXIT
mkdir "$out/rootfs"
docker export "$id" | sudo tar -xf - -C "$out/rootfs"
# Kernel, modules and initramfs are from the same signed Debian package set.
kernel=$(find "$out/rootfs/boot" -maxdepth 1 -type f -name 'vmlinuz-*' | sort -V | tail -1)
test -n "$kernel"
release=${kernel##*/vmlinuz-}
test -f "$out/rootfs/boot/initrd.img-$release"
if [ "$(dpkg --print-architecture)" = arm64 ] && sudo gzip -t "$kernel" 2>/dev/null; then
    sudo gzip -dc "$kernel" > "$out/kernel"
else
    sudo cp "$kernel" "$out/kernel"
fi
sudo chown "$(id -u):$(id -g)" "$out/kernel"
sudo cp "$out/rootfs/boot/initrd.img-$release" "$out/initrd"
sudo chown "$(id -u):$(id -g)" "$out/initrd"
# Sparse ext4 volume populated from the complete root filesystem.
truncate -s 12G "$out/disk.raw"
sudo mkfs.ext4 -F -d "$out/rootfs" "$out/disk.raw"
sudo chown "$(id -u):$(id -g)" "$out/disk.raw"
# Only three reviewed files enter the archive; exclude rootfs staging tree.
tar --sparse -cf "$out/boot-media.tar" -C "$out" kernel initrd disk.raw
