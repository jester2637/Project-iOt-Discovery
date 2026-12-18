#!/bin/sh
# Read only, safe over the existing SSH connection.
set -u
printf 'HOST: '; hostname
printf 'ARCH: '; uname -m
printf 'OS: '; grep '^PRETTY_NAME=' /etc/os-release
printf 'UPTIME: '; uptime -p
printf 'DISK:\n'; df -h /
printf 'RAM:\n'; free -h | head -n 2
printf 'PROJECT IOT: '; systemctl is-active iot-discovery.service || true
printf 'DOCKER: '; command -v docker || true
printf 'COMPOSE: '; docker compose version 2>/dev/null || true
printf 'LISTENERS (8123/21063/8080):\n'
ss -H -ltn | grep -e ':8123 ' -e ':21063 ' -e ':8080 ' || true
printf 'PROJECT IOT HEALTH:\n'
curl -ksS --connect-timeout 2 --max-time 4 https://127.0.0.1:8080/health || true
printf '\n'
