#!/bin/sh
# Read-only smoke checks for the HomeKit pilot (use sudo for Docker details).
set -u
ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
printf 'Project IoT: '; systemctl is-active iot-discovery.service || true
printf 'Home Assistant UI HTTP code: '
curl -s -o /dev/null -w '%{http_code}\n' --connect-timeout 2 --max-time 5 http://127.0.0.1:8123/ || true
printf 'Listening ports:\n'
ss -H -ltn | grep -e ':8080 ' -e ':8123 ' -e ':21063 ' || true
printf 'Docker version: '; docker --version 2>/dev/null || true
printf 'Compose version: '; docker compose version 2>/dev/null || true
if [ "$(id -u)" -eq 0 ] && command -v docker >/dev/null 2>&1; then
  docker compose -f "$ROOT_DIR/compose.yaml" ps
fi
