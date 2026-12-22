#!/bin/sh
# Adds Fire TV Remote to your app menu and puts `firetv-remote` on your PATH.
# User-level only: nothing here needs sudo.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
BIN="$HOME/.local/bin"
mkdir -p "$APPS" "$ICONS" "$BIN"
cp "$DIR/data/firetv-remote.svg" "$ICONS/io.github.firetv_remote.svg"
ln -sf "$DIR/bin/firetv-remote" "$BIN/firetv-remote"
cat > "$APPS/io.github.firetv_remote.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Fire TV Remote
Comment=Control your Fire TV over Wi-Fi
Exec=$DIR/bin/firetv-remote
Icon=io.github.firetv_remote
Terminal=false
Categories=AudioVideo;Video;
Keywords=fire;tv;remote;adb;netflix;
StartupWMClass=io.github.firetv_remote
DESK
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t "${ICONS%/scalable/apps}" 2>/dev/null || true
echo "Installed. Open “Fire TV Remote” from your app menu, or run: firetv-remote"
