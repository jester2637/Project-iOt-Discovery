#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="/home/iotuser/project-iot-discovery"
UNIT_SOURCE="$PROJECT_DIR/deploy/iot-discovery.service"
UNIT_TARGET="/etc/systemd/system/iot-discovery.service"

if [[ ${EUID} -ne 0 ]]; then
  echo "Run this installer with sudo: sudo $PROJECT_DIR/scripts/install-service.sh" >&2
  exit 1
fi

if [[ ! -f "$UNIT_SOURCE" ]]; then
  echo "Missing service definition: $UNIT_SOURCE" >&2
  exit 1
fi

install -m 0644 "$UNIT_SOURCE" "$UNIT_TARGET"
systemctl daemon-reload
systemctl enable --now iot-discovery.service
systemctl --no-pager --full status iot-discovery.service
