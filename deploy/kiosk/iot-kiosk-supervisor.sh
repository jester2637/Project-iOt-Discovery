#!/bin/sh
# Resilient Raspberry Pi touchscreen kiosk; intended for labwc autostart.
# This script does NOT alter Wi-Fi, NetworkManager, or the Project IoT service.
set -u

URL='https://127.0.0.1:8080/touch'
STATE_DIR="${HOME}/.local/state/iot-kiosk"
LOG_FILE="${STATE_DIR}/kiosk.log"
DISABLE_FILE="${STATE_DIR}/disabled"
mkdir -p "${STATE_DIR}" || exit 1
chmod 700 "${STATE_DIR}" 2>/dev/null || true

export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-0}"
export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"

# Prevent launching a second Chromium kiosk when the compositor starts twice.
exec 9>"${STATE_DIR}/lock"
if command -v flock >/dev/null 2>&1; then
  flock -n 9 || exit 0
fi

log() {
  if [ -f "${LOG_FILE}" ] && [ "$(wc -c < "${LOG_FILE}")" -gt 1048576 ]; then
    mv -f "${LOG_FILE}" "${LOG_FILE}.1"
  fi
  printf '%s %s\n' "$(date -Is)" "$*" >> "${LOG_FILE}"
}

restore_desktop() {
  panel_supervisor=$(pgrep -f '/usr/bin/lwrespawn /usr/bin/wf-panel-pi' | head -1 || true)
  if [ -n "$panel_supervisor" ]; then
    kill -CONT "$panel_supervisor" 2>/dev/null || true
  elif ! pgrep -x wf-panel-pi >/dev/null 2>&1; then
    nohup /usr/bin/lwrespawn /usr/bin/wf-panel-pi >/dev/null 2>&1 &
  fi
}

hide_desktop() {
  panel_supervisor=$(pgrep -f '/usr/bin/lwrespawn /usr/bin/wf-panel-pi' | head -1 || true)
  if [ -n "$panel_supervisor" ]; then
    kill -STOP "$panel_supervisor" 2>/dev/null || true
  fi
  pkill -TERM -x wf-panel-pi 2>/dev/null || true
  sleep 1
}

trap restore_desktop EXIT
trap 'exit 0' HUP INT TERM

if [ -e "$DISABLE_FILE" ]; then
  log 'Kiosk disabled by operator; remove the disabled marker to re-enable.'
  exit 0
fi

log 'Kiosk supervisor started.'
failures=0
while [ ! -e "$DISABLE_FILE" ]; do
  # Retry app health before starting Chromium; don't hammer the Pi on failures.
  if ! curl -ksSf --connect-timeout 2 --max-time 3 "$URL" >/dev/null 2>&1; then
    restore_desktop
    failures=$((failures + 1))
    log "Dashboard unavailable; waiting 10 s (attempt $failures)."
    sleep 10
    continue
  fi

  hide_desktop
  launch_time=$(date +%s)
  /usr/bin/chromium \
    --ozone-platform=wayland \
    --enable-wayland-ime \
    --start-maximized \
    --app="$URL" \
    --no-first-run \
    --no-default-browser-check \
    --disable-session-crashed-bubble \
    --ignore-certificate-errors \
    --test-type >> "${LOG_FILE}" 2>&1
  rc=$?
  runtime=$(($(date +%s) - launch_time))
  log "Chromium exited (status=$rc, uptime=${runtime}s); preparing recovery."
  restore_desktop

  # An unexpectedly short-lived browser is treated as a crash loop.
  if [ "$runtime" -lt 30 ]; then
    failures=$((failures + 1))
  else
    failures=0
  fi
  if [ "$failures" -ge 6 ]; then
    log 'Six short-lived Chromium launches; stopping kiosk and restoring desktop.'
    break
  fi
  sleep 8
done
log 'Kiosk supervisor stopped.'
