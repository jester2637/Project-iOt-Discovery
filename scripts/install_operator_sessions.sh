#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="/home/iotuser/project-iot-discovery"
UNIT="iot-discovery.service"
UNIT_TARGET="/etc/systemd/system/iot-discovery.service"
DROPIN_DIR="/etc/systemd/system/iot-discovery.service.d"
DROPIN_TARGET="$DROPIN_DIR/operator-sessions.conf"
TLS_DROPIN="$DROPIN_DIR/tls.conf"
TLS_DIR="$PROJECT_DIR/data/tls"
CERT_FILE="$TLS_DIR/server.crt"
KEY_FILE="$TLS_DIR/server.key"
CA_CERT="$TLS_DIR/local-ca.crt"
SESSION_STORE="$PROJECT_DIR/data/operator_sessions.json"
MARKER="# Managed by Project iOt Discovery operator-session installer"
ACTION="${1:-install}"

operator_configured() {
  [[ -f "$DROPIN_TARGET" ]] && grep -Fqx "$MARKER" "$DROPIN_TARGET" \
    && grep -Fqx "Environment=IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED=1" "$DROPIN_TARGET"
}

tls_configured() {
  [[ -f "$TLS_DROPIN" ]] \
    && grep -Fqx "Environment=IOT_DISCOVERY_TLS_CERTFILE=$CERT_FILE" "$TLS_DROPIN" \
    && grep -Fqx "Environment=IOT_DISCOVERY_TLS_KEYFILE=$KEY_FILE" "$TLS_DROPIN" \
    && [[ -r "$CERT_FILE" && -r "$KEY_FILE" && -r "$CA_CERT" ]]
}

if [[ "$ACTION" == "status" ]]; then
  operator_configured && echo "Operator sessions: configured" || echo "Operator sessions: disabled"
  if [[ -f "$DROPIN_TARGET" ]] && grep -Fqx "Environment=IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_PERSIST=1" "$DROPIN_TARGET"; then
    echo "Trusted local panel persistence: configured"
  else
    echo "Trusted local panel persistence: disabled"
  fi
  tls_configured && echo "Managed TLS prerequisite: ready" || echo "Managed TLS prerequisite: not ready"
  exit 0
fi

if [[ ${EUID} -ne 0 ]]; then
  echo "Run with sudo: sudo $PROJECT_DIR/scripts/install_operator_sessions.sh [--remove]" >&2
  exit 1
fi

if [[ ! -f "$UNIT_TARGET" ]]; then
  echo "Install the appliance service before configuring operator sessions." >&2
  exit 1
fi
install -d -m 0755 "$DROPIN_DIR"

if [[ -f "$DROPIN_TARGET" ]] && ! grep -Fqx "$MARKER" "$DROPIN_TARGET"; then
  echo "Refusing to modify unmanaged drop-in: $DROPIN_TARGET" >&2
  exit 1
fi

backup=""
if [[ -f "$DROPIN_TARGET" ]]; then
  backup="$(mktemp)"
  cp -p "$DROPIN_TARGET" "$backup"
fi

rollback() {
  if [[ -n "$backup" && -f "$backup" ]]; then
    cp -p "$backup" "$DROPIN_TARGET"
  else
    rm -f "$DROPIN_TARGET"
  fi
  systemctl daemon-reload || true
  systemctl restart "$UNIT" || true
}

if [[ "$ACTION" == "--remove" ]]; then
  rm -f "$DROPIN_TARGET"
  rm -f "$SESSION_STORE"
elif [[ "$ACTION" == "install" ]]; then
  if ! tls_configured; then
    echo "Managed HTTPS is required first. Generate TLS material and run sudo ./scripts/install_local_tls.sh." >&2
    rm -f "$backup"
    exit 1
  fi
  temp="$(mktemp "$DROPIN_DIR/.operator-sessions.XXXXXX")"
  cat > "$temp" <<EOF
$MARKER
[Service]
Environment=IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED=1
Environment=IOT_DISCOVERY_OPERATOR_SESSION_TTL=900
Environment=IOT_DISCOVERY_OPERATOR_PAIRING_TTL=120
Environment=IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_PERSIST=1
Environment=IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_TTL=2592000
Environment=IOT_DISCOVERY_OPERATOR_SESSION_STORE=$SESSION_STORE
EOF
  chmod 0644 "$temp"
  mv "$temp" "$DROPIN_TARGET"
else
  echo "Unknown action: $ACTION" >&2
  rm -f "$backup"
  exit 2
fi

systemctl daemon-reload
systemctl enable "$UNIT" >/dev/null
if ! systemctl restart "$UNIT"; then
  echo "Service restart failed; rolling back operator-session configuration." >&2
  rollback
  rm -f "$backup"
  exit 1
fi
if ! systemctl is-active --quiet "$UNIT"; then
  echo "Service did not become active; rolling back operator-session configuration." >&2
  rollback
  rm -f "$backup"
  exit 1
fi
rm -f "$backup"

if [[ "$ACTION" == "--remove" ]]; then
  echo "Operator sessions disabled. Managed TLS remains unchanged."
else
  echo "Operator sessions enabled with 15-minute remote sessions and 2-minute one-time pairing tickets."
  echo "Loopback-bound trusted panel sessions persist for up to 30 days across service restarts."
  echo "Physical device control gates remain unchanged."
  echo "Generate a ticket as iotuser with: ./.venv/bin/python scripts/operator_pair.py"
fi
