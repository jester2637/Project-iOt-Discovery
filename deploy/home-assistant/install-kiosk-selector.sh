#!/bin/sh
# One-time user-level installation. Leaves current kiosk target on Project IoT;
# preserves the original script with a private backup. Does not start/stop
# Chromium, reboot, or modify Wayland/NetworkManager.
set -eu
if [ "$(id -u)" -eq 0 ]; then
    echo 'Run as iotuser, not with sudo.' >&2
    exit 1
fi
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
TARGET="$HOME/.local/bin/iot-kiosk.sh"
BACKUP="$HOME/.local/bin/iot-kiosk.sh.pre-dashboard-mode.bak"
MODE_DIR="$HOME/.config/project-iot"
MODE_FILE="$MODE_DIR/kiosk-mode"
test -f "$ROOT/iot-kiosk-v2.sh"
test -r "$TARGET"
if [ -e "$BACKUP" ]; then
    echo 'Existing kiosk backup found: refusing to overwrite it.' >&2
    exit 1
fi
# Refuse unknown startup scripts; never overwrite another user's changes.
if ! grep -q "URL='https://127.0.0.1:8080/touch'" "$TARGET" || \
   ! grep -q 'restore_desktop()' "$TARGET"; then
    echo 'Current launcher differs from verified baseline. Manual review required.' >&2
    exit 1
fi
umask 077
mkdir -p "$MODE_DIR"
chmod 700 "$MODE_DIR"
if [ ! -e "$MODE_FILE" ]; then printf 'project-iot\n' > "$MODE_FILE"; fi
cp -p "$TARGET" "$BACKUP"
cp "$ROOT/iot-kiosk-v2.sh" "$TARGET"
chmod 755 "$TARGET"
sh -n "$TARGET" "$ROOT/manage-kiosk-mode.sh"
echo 'PASS: reversible kiosk selector installed; mode is still:'
cat "$MODE_FILE"
echo 'Existing Chromium process and graphical session were not touched.'
echo "Rollback: cp '$BACKUP' '$TARGET' (as iotuser)"
