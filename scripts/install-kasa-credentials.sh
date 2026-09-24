#!/usr/bin/env bash
set -euo pipefail

SERVICE="iot-discovery.service"
CRED_DIR="/etc/iot-discovery/credentials"
DROPIN_DIR="/etc/systemd/system/${SERVICE}.d"
DROPIN_FILE="${DROPIN_DIR}/kasa-credentials.conf"

if [[ ${EUID} -ne 0 ]]; then
  echo "Run this installer with sudo." >&2
  exit 1
fi

if [[ "${1:-}" == "--remove" ]]; then
  rm -f "${CRED_DIR}/kasa_username" "${CRED_DIR}/kasa_password" "${DROPIN_FILE}"
  systemctl daemon-reload
  systemctl restart "${SERVICE}"
  echo "Kasa credentials removed; ${SERVICE} restarted."
  exit 0
fi

systemctl cat "${SERVICE}" >/dev/null
read -r -p "TP-Link/Kasa account username or email: " kasa_username
read -r -s -p "TP-Link/Kasa account password: " kasa_password
echo
trap 'unset kasa_username kasa_password' EXIT
if [[ -z "${kasa_username}" || -z "${kasa_password}" ]]; then
  echo "Username and password are both required." >&2
  exit 1
fi

install -d -m 0700 -o root -g root "${CRED_DIR}"
install -d -m 0755 -o root -g root "${DROPIN_DIR}"
install -m 0600 -o root -g root /dev/null "${CRED_DIR}/kasa_username"
install -m 0600 -o root -g root /dev/null "${CRED_DIR}/kasa_password"
printf '%s' "${kasa_username}" > "${CRED_DIR}/kasa_username"
printf '%s' "${kasa_password}" > "${CRED_DIR}/kasa_password"

cat > "${DROPIN_FILE}" <<EOF
[Service]
LoadCredential=kasa_username:${CRED_DIR}/kasa_username
LoadCredential=kasa_password:${CRED_DIR}/kasa_password
EOF
chmod 0644 "${DROPIN_FILE}"

unset kasa_username kasa_password
systemctl daemon-reload
systemctl restart "${SERVICE}"
sleep 1
systemctl is-active --quiet "${SERVICE}"
echo "Kasa credentials installed via systemd LoadCredential; ${SERVICE} is active."
echo "Use '$0 --remove' to remove them later."
