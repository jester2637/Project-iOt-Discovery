# Project IoT kiosk watchdog (staged; not installed automatically)

The existing `/home/iotuser/.local/bin/iot-kiosk.sh` launches Chromium only once; after it exits, the dashboard disappears until re-login/restart. This candidate replacement adds a simple supervised restart loop with health checks, basic log rotation, backoff, and desktop recovery. It **does not change the Wi-Fi connection**.

## Safe deployment

1. Save `~/.local/bin/iot-kiosk.sh` as `~/.local/bin/iot-kiosk.sh.pre-watchdog.bak`. Keep ownership and permissions.
2. Verify the repository branch contains `deploy/kiosk/iot-kiosk-supervisor.sh`. Run `sh -n deploy/kiosk/iot-kiosk-supervisor.sh`.
3. Install to the existing autostart target only after you have local/remote desktop access and a rollback plan:

   ```bash
   install -m 755 deploy/kiosk/iot-kiosk-supervisor.sh /home/iotuser/.local/bin/iot-kiosk.sh
   ```

4. Restart only the graphical session during an approved window. **Do not restart NetworkManager**. The compositor's existing `~/.config/labwc/autostart` already invokes the target script.
5. Observe `~/.local/state/iot-kiosk/kiosk.log`. Test a browser process exit and confirm automatic restart; test six rapid exits and confirm the desktop is restored.

## Manual recovery / rollback

- To keep the kiosk off on the next start, `touch ~/.local/state/iot-kiosk/disabled`, then close the browser. The watchdog exits and restores the desktop.
- To re-enable, remove `~/.local/state/iot-kiosk/disabled` and start the kiosk once from the graphical session.
- To roll back, restore `~/.local/bin/iot-kiosk.sh.pre-watchdog.bak` over `~/.local/bin/iot-kiosk.sh`.
- The existing `--ignore-certificate-errors` flag was intentionally carried forward to avoid changing the active local TLS behavior in this reliability patch. Replace it with a trusted local certificate/CA in a separately tested hardening change.

No unattended rollout. This fixes an observed one-shot launcher deficiency, **not** the independent Wi-Fi disconnect. Capture root NetworkManager/kernel logs before deciding radio settings.
