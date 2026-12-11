#!/bin/sh
# Project IoT / Home Assistant reversible Raspberry Pi kiosk.
# Deliberately one-shot: closing Chromium restores desktop so the owner can
# recover Wi-Fi manually. Never loops or relaunches the browser after close.
#
# Default stays Project IoT until explicitly opted into the Home Assistant UI.
# Only reads local config. No sudo, credentials, tokens or LAN settings.
set -u
CONFIG_DIR="$HOME/.config/project-iot"
MODE_FILE="$CONFIG_DIR/kiosk-mode"
PROJECT_IOT_URL='https://127.0.0.1:8080/touch'
HA_URL='http://127.0.0.1:8123/project-iot/quick'
MODE='project-iot'
if [ -r "$MODE_FILE" ]; then
    raw_mode=$(head -n 1 "$MODE_FILE" | tr -d '\r\n')
    case "$raw_mode" in
        project-iot|home-assistant) MODE="$raw_mode" ;;
        *) printf 'Unknown kiosk mode; defaulting to Project IoT.\n' >&2 ;;
    esac
fi

export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-0}"
export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"

restore_desktop() {
    panel_supervisor=$(pgrep -f '/usr/bin/lwrespawn /usr/bin/wf-panel-pi' | head -1 || true)
    if [ -n "$panel_supervisor" ]; then
        kill -CONT "$panel_supervisor" 2>/dev/null || true
    elif ! pgrep -x wf-panel-pi >/dev/null 2>&1; then
        nohup /usr/bin/lwrespawn /usr/bin/wf-panel-pi >/dev/null 2>&1 &
    fi
}
trap restore_desktop EXIT HUP INT TERM

project_iot_ready() {
    curl -ksSf --connect-timeout 2 --max-time 3 https://127.0.0.1:8080/health >/dev/null 2>&1
}
ha_ready() {
    # GET / only proves the frontend is responding, NOT that Chromium is signed in.
    curl -fsS --connect-timeout 2 --max-time 3 http://127.0.0.1:8123/ >/dev/null 2>&1
}
select_target() {
    if [ "$MODE" = 'home-assistant' ] && ha_ready; then
        TARGET='home-assistant'
        URL="$HA_URL"
        return 0
    fi
    if project_iot_ready; then
        TARGET='project-iot'
        URL="$PROJECT_IOT_URL"
        return 0
    fi
    return 1
}

TARGET=''
URL=''
# Wait bounded time for the chosen app. HA mode falls back safely to the
# existing Project IoT dashboard when HA isn't available.
for i in $(seq 1 60); do
    if select_target; then
        break
    fi
    sleep 1
done
if [ -z "$TARGET" ]; then
    printf 'No local dashboard became ready; showing Raspberry Pi desktop.\n' >&2
    exit 1
fi
printf 'Project IoT kiosk launching %s. Close Chromium to return to desktop.\n' "$TARGET"

# Preserve the existing behavior of hiding the Pi panel only while the app
# is actually running. The EXIT trap restores it without a restart watchdog.
panel_supervisor=$(pgrep -f '/usr/bin/lwrespawn /usr/bin/wf-panel-pi' | head -1 || true)
if [ -n "$panel_supervisor" ]; then
    kill -STOP "$panel_supervisor" 2>/dev/null || true
fi
pkill -TERM -x wf-panel-pi 2>/dev/null || true
sleep 0.4

if [ "$TARGET" = 'home-assistant' ]; then
    # Separate HA frontend, no certificate bypass or embedded HA credentials.
    # The Pi Chromium profile must be signed into HA through the user interface.
    /usr/bin/chromium --ozone-platform=wayland --enable-wayland-ime \
        --start-maximized --app="$URL" --no-first-run \
        --no-default-browser-check --disable-session-crashed-bubble
else
    # Preserve original Project IoT self-signed cert/Chromium pilot flags.
    /usr/bin/chromium --ozone-platform=wayland --enable-wayland-ime \
        --start-maximized --app="$URL" --no-first-run \
        --no-default-browser-check --disable-session-crashed-bubble \
        --ignore-certificate-errors --test-type
fi
exit $?
