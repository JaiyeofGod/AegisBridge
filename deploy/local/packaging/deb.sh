#!/bin/sh
# Package the frozen setup UI. No post-install network or privileged runtime actions.
set -eu
test -x dist/AegisBridgeSetup/AegisBridgeSetup
arch=$(dpkg --print-architecture)
case "$arch" in amd64|arm64) ;; *) exit 1 ;; esac
temp=$(mktemp -d)
chmod 0755 "$temp"
trap 'rm -rf "$temp"' EXIT
mkdir -p "$temp/DEBIAN" "$temp/opt/aegisbridge-setup" "$temp/usr/share/applications"
cp -a dist/AegisBridgeSetup/. "$temp/opt/aegisbridge-setup/"
cat > "$temp/DEBIAN/control" <<EOF
Package: aegisbridge-setup
Version: 0.1.0
Architecture: $arch
Maintainer: AegisBridge
Depends: libc6, libx11-6, libxext6, libxrender1, libxft2, libfontconfig1
Description: AegisBridge local security workspace setup preview
 Install and manage a private local application workspace with verified media.
EOF
cat > "$temp/usr/share/applications/aegisbridge-setup.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=AegisBridge Setup
Exec=/opt/aegisbridge-setup/AegisBridgeSetup
Terminal=false
Categories=System;Security;
EOF
dpkg-deb --build --root-owner-group "$temp" "dist/AegisBridgeSetup-linux-$arch.deb"
