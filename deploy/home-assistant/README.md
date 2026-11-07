# Project IoT — Home Assistant / Apple Home pilot

**Deployment is separate and opt-in.** Project IoT stays running as a systemd service on 8080 and retains discovery, state, diagnostics, MCP, and its own special-purpose control gates.

## Design

HomePod / Siri and Apple Home -> **HomeKit Bridge** -> **Home Assistant** -> supported smart devices.
Pi touchscreen (after validation) -> **Home Assistant built-in dashboard**.
Project IoT -> **separate local-first discovery and diagnostic service**.

Native HA integrations perform device writes directly. They **do not** pass through Project IoT's operator control grants, lease checks or approvals. Do not expose dangerous devices or bulk import discovered devices.

## Deployment on the existing Raspberry Pi 5

Environment confirmed: Debian 13 (trixie), aarch64, 7 GB available RAM, 78 GB available space, no Docker binary as of Nov 7 2026. Wi-Fi instability is a known separate issue, intentionally deferred. Do not change NetworkManager, router, DNS, or touchscreen launcher here.

1. Install Docker Engine + Compose V2 using Debian's `docker.io` and `docker-compose` packages, with local sudo. Verify `docker compose version`.
2. On Pi, from this directory run `mkdir -p config && chmod 700 config && cp configuration.yaml.example config/configuration.yaml && chmod 600 config/configuration.yaml`. The config/ directory is gitignored.
3. Run `sh preflight.sh` and `sudo docker compose config`. Confirm only expected ports/services.
4. Run `sudo docker compose up -d`; check `sudo docker compose ps` and `sudo docker compose logs --tail=80 homeassistant`.
5. Open `http://192.168.99.129:8123` from trusted LAN, complete local admin setup. **Do not port-forward 8123**. The HomeKit Bridge is configured by YAML: **do not create a second HomeKit Bridge** in the UI.
6. Pair on iPhone in Apple Home; Home Assistant's HomeKit integration provides the PIN or QR in its notifications. Confirm only `Project IoT Bridge Test` appears and that it toggles with Siri. It controls **no physical device**.
7. After the virtual pilot, add just **one approved Kasa light** using Home Assistant's TP-Link Smart Home integration, confirm state and device identity, then explicitly add the correct HA entity ID to `homekit.filter.include_entities`, restart Home Assistant and test. **Do not remove the explicit allowlist.**

## Touchscreen

Do not redirect the Pi kiosk yet. Its `/home/iotuser/.local/bin/iot-kiosk.sh` is deliberately one-shot: the owner closes Chromium to access desktop Wi-Fi settings. Preserve this exit path. When HA is stable and tested on a touch browser, change only the kiosk URL after a separate review and backup, retaining a clear Project IoT diagnostics shortcut.

## Operations / rollback

- `sudo docker compose ps`; `sudo docker compose logs --tail=100 homeassistant`
- Stop this deployment: `sudo docker compose down`. Does not touch Project IoT.
- Sensitive runtime assets in `config/` include pairing credentials and Home Assistant tokens. Secure backups offline, never commit.
- Host network enables mDNS. Apple pairing requires working same-LAN multicast UDP 5353 and TCP 21063. HA UI TCP 8123.
- No privileged mode / Bluetooth radio in the pilot. Add explicit permissions only for an approved feature later.
- No Home Assistant OS Supervisor/add-on store with Container installation.

References:
- https://www.home-assistant.io/installation/linux
- https://www.home-assistant.io/integrations/homekit/
- https://www.home-assistant.io/integrations/tplink/
