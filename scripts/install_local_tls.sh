#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="/home/iotuser/project-iot-discovery"
UNIT_SOURCE="$PROJECT_DIR/deploy/iot-discovery.service"
UNIT_TARGET="/etc/systemd/system/iot-discovery.service"
DROPIN_DIR="/etc/systemd/system/iot-discovery.service.d"
DROPIN_TARGET="$DROPIN_DIR/tls.conf"
TLS_DIR="$PROJECT_DIR/data/tls"
CERT_FILE="$TLS_DIR/server.crt"
KEY_FILE="$TLS_DIR/server.key"
CA_CERT="$TLS_DIR/local-ca.crt"
CA_KEY="$TLS_DIR/local-ca.key"
ACTION="${1:-install}"

if [[ ${EUID} -ne 0 ]]; then
  echo "Run with sudo: sudo $PROJECT_DIR/scripts/install_local_tls.sh [--remove]" >&2
  exit 1
fi

if [[ ! -f "$UNIT_SOURCE" ]]; then
  echo "Missing service definition: $UNIT_SOURCE" >&2
  exit 1
fi

install -m 0644 "$UNIT_SOURCE" "$UNIT_TARGET"
install -d -m 0755 "$DROPIN_DIR"

if [[ "$ACTION" == "--remove" ]]; then
  rm -f "$DROPIN_TARGET"
elif [[ "$ACTION" == "install" ]]; then
  if [[ ! -r "$CERT_FILE" || ! -r "$KEY_FILE" || ! -r "$CA_CERT" || ! -r "$CA_KEY" ]]; then
    echo "Generate TLS material first: python3 scripts/generate_local_tls.py --ip <pi-address>" >&2
    exit 1
  fi
  chown iotuser:iotuser "$CERT_FILE" "$KEY_FILE" "$CA_CERT"
  chmod 0644 "$CERT_FILE" "$CA_CERT"
  chmod 0600 "$KEY_FILE"
  chown root:root "$CA_KEY"
  chmod 0600 "$CA_KEY"
  cat > "$DROPIN_TARGET" <<EOF
[Service]
Environment=IOT_DISCOVERY_TLS_CERTFILE=$CERT_FILE
Environment=IOT_DISCOVERY_TLS_KEYFILE=$KEY_FILE
EOF
  chmod 0644 "$DROPIN_TARGET"
else
  echo "Unknown action: $ACTION" >&2
  exit 2
fi

systemctl daemon-reload
systemctl enable iot-discovery.service >/dev/null
systemctl restart iot-discovery.service
systemctl --no-pager --full status iot-discovery.service

if [[ "$ACTION" == "--remove" ]]; then
  echo "Native TLS disabled; appliance returned to HTTP on its configured port."
else
  echo "Native TLS enabled. Operator sessions remain unchanged and are not enabled by this installer."
fi
