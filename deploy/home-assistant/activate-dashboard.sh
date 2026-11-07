#!/bin/sh
# Apply the already-staged room dashboard. User runs with sudo at the Pi console.
# Does not change Wi-Fi, Project IoT, HomeKit allowlist, or touch kiosk.
set -eu
if [ "$(id -u)" -ne 0 ]; then
    printf 'Run with sudo at Pi terminal: sudo sh %s\n' "$0" >&2
    exit 1
fi
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
CFG="$ROOT/config/configuration.yaml"
DASH="$ROOT/config/project-iot-dashboard.yaml"
test -r "$CFG" && test -r "$DASH"
grep -q 'project-iot:' "$CFG"
grep -q 'filename: project-iot-dashboard.yaml' "$CFG"
grep -q 'switch.office_office' "$CFG"
if ! systemctl is-active --quiet iot-discovery.service; then
    echo 'Project IoT unhealthy; aborting before HA restart' >&2
    exit 1
fi
echo 'Checking Home Assistant YAML and integration configuration inside container...'
docker exec project-iot-homeassistant python -m homeassistant --script check_config --config /config
echo 'Configuration check passed. Restarting ONLY Home Assistant...'
docker compose -f "$ROOT/compose.yaml" restart homeassistant
echo 'Waiting for the Home Assistant frontend...'
count=0
while [ "$count" -lt 45 ]; do
    if curl -fsS --connect-timeout 2 --max-time 2 http://127.0.0.1:8123/ >/dev/null 2>&1; then
        break
    fi
    count=$((count + 1))
    sleep 2
done
if ! curl -fsS --connect-timeout 2 --max-time 5 http://127.0.0.1:8123/ >/dev/null; then
    echo 'Home Assistant frontend not ready; inspect docker logs. Project IoT remains separate.' >&2
    exit 1
fi
if ! systemctl is-active --quiet iot-discovery.service; then
    echo 'WARN: Project IoT is not active after HA restart.' >&2
    exit 1
fi
echo 'PASS: HA is online; Project IoT service is active.'
echo 'Open http://192.168.99.129:8123/project-iot/quick'
echo 'The existing Pi touchscreen kiosk has NOT been redirected.'
