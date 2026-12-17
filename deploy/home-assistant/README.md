# Project IoT — Home Assistant / Apple Home pilot

**Deployment is separate and opt-in.** Project IoT stays running as a systemd service on 8080 and retains discovery, state, diagnostics, MCP, and its own special-purpose control gates.

## Design

HomePod / Siri and Apple Home -> **HomeKit Bridge** -> **Home Assistant** -> supported smart devices.
Pi touchscreen (after validation) -> **Home Assistant built-in dashboard**.
Project IoT -> **separate local-first discovery and diagnostic service**.

Native HA integrations perform device writes directly. They **do not** pass through Project IoT's operator control grants, lease checks or approvals. Do not expose dangerous devices or bulk import discovered devices.

## Deployment on the existing Raspberry Pi 5

Environment confirmed: Debian 13 (trixie), aarch64 Pi 5; Docker Engine and Home Assistant Container have been deployed successfully. The existing Wi-Fi reliability issue is explicitly deferred; this work does not change NetworkManager, routers, DNS, or wireless settings.

1. Install Docker Engine + Compose V2 using Debian's `docker.io` and `docker-compose` packages, with local sudo. Verify `docker compose version`.
2. On Pi, from this directory run `mkdir -p config && chmod 700 config && cp configuration.yaml.example config/configuration.yaml && chmod 600 config/configuration.yaml`. The config/ directory is gitignored.
3. Run `sh preflight.sh` and `sudo docker compose config`. Confirm only expected ports/services.
4. Run `sudo docker compose up -d`; check `sudo docker compose ps` and `sudo docker compose logs --tail=80 homeassistant`.
5. Open `http://192.168.99.129:8123` from trusted LAN, complete local admin setup. **Do not port-forward 8123**. The HomeKit Bridge is configured by YAML: **do not create a second HomeKit Bridge** in the UI.
6. Pair on iPhone in Apple Home; Home Assistant's HomeKit integration provides the PIN or QR in its notifications. Confirm only `Project IoT Bridge Test` appears and that it toggles with Siri. It controls **no physical device**.
7. After the virtual pilot, add just **one approved Kasa light** using Home Assistant's TP-Link Smart Home integration, confirm state and device identity, then explicitly add the correct HA entity ID to `homekit.filter.include_entities`, restart Home Assistant and test. **Do not remove the explicit allowlist.**

## Room-oriented Home Assistant dashboard

A separate built-in Home Assistant YAML dashboard is deployed from `project-iot-dashboard.yaml` to `config/project-iot-dashboard.yaml`, registered under `lovelace.dashboards.project-iot`.

- **Seven views:** Quick, Downstairs, Upstairs, Media, Project IoT diagnostics, Local Kasa Test, and **System Status**.
- All **19** Kasa devices are registered through Home Assistant's native TP-Link integration and matched to Project IoT by MAC. Main room views use the **16 non-motion** native light/fan controls. The remaining three motion-aware controls are intentionally omitted from actuation tiles.
- **System Status** is read-only: it reports the four accepted Siri accessories, the aggregate state availability of all 19 local Kasa primary controls, the enable/disable status of three motion-sensing features (not live motion-detection events), and third-party thermostat/TV availability. Built-in Home Assistant Markdown templates only.
- **HomeKit strict allowlist:** four user-validated physical accessories (Office HS200, Master Bedroom Spotlight HS220, Stairs KS230, Upstairs Hallway KS230) plus the harmless virtual test switch. Nothing else is exported to Siri.
- **Does not replace** the normal Home Assistant Overview dashboard or native Project IoT discovery/diagnostics platform.
- Owner has already restarted Home Assistant to register this dashboard. Subsequent YAML view updates take effect on frontend reload, without changing the main HA configuration.

On the Pi terminal, after this repository is pulled, run:

```sh
sudo sh /home/iotuser/project-iot-homekit/deploy/home-assistant/activate-dashboard.sh
```

To check current dashboard entity availability from recorder's last stored state (read-only):

```sh
/home/iotuser/project-iot-discovery/.venv/bin/python /home/iotuser/project-iot-homekit/deploy/home-assistant/audit_dashboard_states.py
```

To preview the dashboard **on the Pi's own touchscreen** without replacing the existing boot-time kiosk, launch `deploy/home-assistant/preview-dashboard-on-pi.sh` from the logged-in Pi graphical session; sign into Home Assistant if prompted and close the preview window to return. This does not change kiosk autostart, Wi-Fi or Project IoT.

The script runs the official Home Assistant configuration check **before** restarting only Home Assistant, waits for its HTTP service, and confirms Project IoT remains active. Visit `http://192.168.99.129:8123/project-iot/quick` after it completes. A failure leaves the original Project IoT touch UI untouched. Config rollback: restore `config/configuration.yaml.pre-dashboard-20261107.bak` and restart HA; removing this additional dashboard does not affect its HomeKit Bridge configuration.

For device-by-device native migration see `docs/homekit-kasa-migration-matrix-2026-11-07.md` in the repository.

## Touchscreen: reversible launcher

The Pi's graphical login still autostarts `/home/iotuser/.local/bin/iot-kiosk.sh` through Labwc. A **non-elevated, reversible launcher** is now installed at that same path, backed up as `/home/iotuser/.local/bin/iot-kiosk.sh.pre-dashboard-mode.bak`. The `~/.config/project-iot/kiosk-mode` file currently remains `project-iot`, keeping the original `https://127.0.0.1:8080/touch` interface as the **default**. No live graphical process was restarted during installation.

The launcher supports two next-launch modes:

- `project-iot` — original kiosk as before, including its current local self-signed certificate handling.
- `home-assistant` — `http://127.0.0.1:8123/project-iot/quick`, with bounded local readiness checks and fallback to the original Project IoT touchscreen if the HA service is unavailable. The Chromium profile must be **logged into Home Assistant by the user**; no HA token/password is embedded in the launcher.

To inspect and select which kiosk launches at the **next** graphical login or manual start, as `iotuser` **without sudo**:

```sh
sh /home/iotuser/project-iot-homekit/deploy/home-assistant/manage-kiosk-mode.sh status
sh /home/iotuser/project-iot-homekit/deploy/home-assistant/manage-kiosk-mode.sh home-assistant
# or return to old behavior:
sh /home/iotuser/project-iot-homekit/deploy/home-assistant/manage-kiosk-mode.sh project-iot
```

These commands **do not restart Chromium**, reconfigure Wi-Fi, or reboot the Pi. Closing the kiosk window remains a deliberate exit to the desktop (no auto-relaunch watchdog). **Do not change the default to HA** until a user has logged into Home Assistant from the Pi's Chromium session and accepted the touchscreen layout.

Rollback the launcher itself (as `iotuser`, no sudo):

```sh
cp /home/iotuser/.local/bin/iot-kiosk.sh.pre-dashboard-mode.bak /home/iotuser/.local/bin/iot-kiosk.sh
```

The original Project IoT diagnostics link is retained inside the HA dashboard.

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
