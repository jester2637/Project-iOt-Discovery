#!/bin/sh
# One-time, foreground, locally authorized installation. No reboot and no Wi-Fi changes.
set -eu
if [ "$(id -u)" -ne 0 ]; then
  echo "Run this locally using: sudo sh $0" >&2
  exit 1
fi
ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. /etc/os-release
if [ "$ID" != "debian" ] || [ "$VERSION_CODENAME" != "trixie" ]; then
  echo "This installer was verified only for the live Pi running Debian 13 (trixie); refusing to guess." >&2
  exit 1
fi
if [ "$(dpkg --print-architecture)" != "arm64" ]; then
  echo "Expected an ARM64 Raspberry Pi; installation stopped." >&2
  exit 1
fi
if [ ! -r "$ROOT_DIR/compose.yaml" ] || [ ! -r "$ROOT_DIR/configuration.yaml.example" ]; then
  echo "Missing staged deployment files in $ROOT_DIR." >&2
  exit 1
fi
if [ ! -f "$ROOT_DIR/config/configuration.yaml" ]; then
  install -d -m 700 "$ROOT_DIR/config"
  cp "$ROOT_DIR/configuration.yaml.example" "$ROOT_DIR/config/configuration.yaml"
  chmod 600 "$ROOT_DIR/config/configuration.yaml"
fi
echo "Checking Project IoT before container installation..."
if ! systemctl is-active --quiet iot-discovery.service; then
  echo "Project IoT service is not active. Refusing to install into unknown state." >&2
  exit 1
fi
if ! curl -ksSf --connect-timeout 2 --max-time 5 https://127.0.0.1:8080/health >/dev/null; then
  echo "Project IoT health check failed; aborting." >&2
  exit 1
fi
if ss -H -ltn | grep -q -e ':8123 ' -e ':21063 '; then
  echo "Home Assistant/HomeKit TCP port already occupied; refusing to collide with it." >&2
  ss -H -ltn | grep -e ':8123 ' -e ':21063 ' || true
  exit 1
fi
if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  echo "Installing Debian's Docker Engine and Docker Compose V2 packages..."
  apt-get update
  DEBIAN_FRONTEND=noninteractive apt-get install -y docker.io docker-compose
fi
systemctl enable --now docker
docker compose -f "$ROOT_DIR/compose.yaml" config --quiet
echo "Starting Home Assistant (host networking, virtual test entity only)..."
docker compose -f "$ROOT_DIR/compose.yaml" up -d
echo "--- Container ---"
docker compose -f "$ROOT_DIR/compose.yaml" ps
echo "--- Project IoT after start ---"
systemctl is-active iot-discovery.service
curl -ksSf --connect-timeout 2 --max-time 5 https://127.0.0.1:8080/health >/dev/null && echo "Project IoT remains healthy"
echo "Home Assistant may need several minutes for initial boot; visit http://192.168.99.129:8123 from your LAN."
echo "To stop only Home Assistant: sudo docker compose -f $ROOT_DIR/compose.yaml down"
