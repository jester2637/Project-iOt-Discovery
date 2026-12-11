#!/bin/sh
# Optional GUI preview, *not* a replacement for the stable Project IoT kiosk.
# Run as iotuser from the Pi graphical desktop; no sudo, no network changes.
set -eu
if [ "$(id -u)" = 0 ]; then
  echo "Run as the logged-in iotuser, not with sudo" >&2
  exit 1
fi
URL='http://127.0.0.1:8123/project-iot/quick'
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-0}"
export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"
if ! curl -fsS --connect-timeout 2 --max-time 6 http://127.0.0.1:8123/ >/dev/null; then
  echo "Home Assistant is not responding on the Pi. Existing kiosk is unchanged." >&2
  exit 1
fi
echo "Launching a separate HA dashboard window. Sign in through the browser if asked."
echo "Close the window to return to the existing desktop/kiosk."
exec /usr/bin/chromium --ozone-platform=wayland --enable-wayland-ime --new-window   --start-maximized --app="$URL" --no-first-run --no-default-browser-check   --disable-session-crashed-bubble
