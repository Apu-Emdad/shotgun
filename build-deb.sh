#!/bin/sh
# Build shotgun_<version>_all.deb in this folder. No sudo needed.
set -e
cd "$(dirname "$0")"
VERSION=0.6.0
ROOT=$(mktemp -d)
trap 'rm -rf "$ROOT"' EXIT
chmod 755 "$ROOT"

install -Dm755 shotgun.py "$ROOT/usr/bin/shotgun"
install -Dm644 -t "$ROOT/usr/share/shotgun/icons" icons/*.svg
install -Dm644 -t "$ROOT/usr/share/gnome-shell/extensions/shotgun@io.github.shotgun" extension/*
install -Dm644 shotgun.desktop "$ROOT/usr/share/applications/io.github.shotgun.desktop"
install -Dm644 shotgun-autostart.desktop "$ROOT/etc/xdg/autostart/io.github.shotgun.desktop"
install -Dm644 README.md "$ROOT/usr/share/doc/shotgun/README.md"
mkdir -p "$ROOT/DEBIAN"
cat > "$ROOT/DEBIAN/control" <<CONTROL
Package: shotgun
Version: $VERSION
Architecture: all
Maintainer: shotgun contributors <noreply@example.com>
Depends: python3, python3-gi, python3-gi-cairo, python3-cairo, gir1.2-gtk-4.0 (>= 4.10), xdg-desktop-portal, gir1.2-gstreamer-1.0, gstreamer1.0-pipewire, gstreamer1.0-plugins-base, pipewire-bin, sound-theme-freedesktop
Section: graphics
Priority: optional
Description: Screenshot and annotate tool for Wayland
 Draw a rectangle on the live screen, mark it up, then copy or save it.
 The screen is read through xdg-desktop-portal.
CONTROL
echo /etc/xdg/autostart/io.github.shotgun.desktop > "$ROOT/DEBIAN/conffiles"
dpkg-deb --build --root-owner-group "$ROOT" "shotgun_${VERSION}_all.deb"
