#!/bin/sh
# Activate user-tested HomeKit dimmers on the already-paired Project IoT Bridge.
# Requires sudo in a Pi terminal. Does not reboot the Pi, alter Wi-Fi,
# toggle physical loads, expand beyond the 5-entity allowlist, or reset pairing.
set -eu

if [ "$(id -u)" -ne 0 ]; then
  echo "Run with sudo from the Pi terminal." >&2
  exit 1
fi

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
CFG="$ROOT/config/configuration.yaml"
test -r "$CFG"

if ! grep -q '^  - name: Project IoT Bridge$' "$CFG"; then
  echo "Expected paired HomeKit bridge not present; refusing restart." >&2
  exit 1
fi

PY="/home/iotuser/project-iot-discovery/.venv/bin/python"
"$PY" "$ROOT/validate_dashboard.py"

if ! systemctl is-active --quiet iot-discovery.service; then
  echo "Project IoT service is not active; stopping." >&2
  exit 1
fi

echo "Checking complete HA configuration in the running container..."
docker exec project-iot-homeassistant python -m homeassistant --script check_config --config /config

echo "Restarting Home Assistant only; Project IoT and Wi-Fi are unchanged..."
docker compose -f "$ROOT/compose.yaml" restart homeassistant

count=0
while [ "$count" -lt 50 ]; do
  if curl -fsS --connect-timeout 2 --max-time 3 http://127.0.0.1:8123/ >/dev/null 2>&1 && \
     ss -ltn | grep -q ':21063 '; then
    break
  fi
  count=$((count + 1))
  sleep 2
done

if ! curl -fsS --connect-timeout 3 --max-time 5 http://127.0.0.1:8123/ >/dev/null; then
  echo "HA frontend not responding. Inspect its logs; previous config backup is available." >&2
  exit 1
fi
if ! ss -ltn | grep -q ':21063 '; then
  echo "HA is online but HomeKit HAP port 21063 not yet listening; inspect HA logs." >&2
  exit 1
fi
if ! systemctl is-active --quiet iot-discovery.service; then
  echo "Project IoT service not active after HA restart; investigate." >&2
  exit 1
fi

echo "PASS: HA frontend, HomeKit listener and Project IoT all active."
echo "The prior HomeKit configuration is backed up at:"
echo "$ROOT/config/configuration.yaml.pre-three-dimmers-20261107.bak"
echo "Now test the three new lights (including brightness) in Apple Home/Siri."
