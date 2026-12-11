# Phase 0 checkpoint — Raspberry Pi Wi-Fi idle dropouts (2026-11-07)

## Read-only evidence (obtained over existing SSH)

- Host `iOt-RPi5`, address `192.168.99.129`, Debian 13 (trixie), `aarch64`, ~30 days uptime at 11:06 EST on November 7.
- `wlan0` Broadcom `brcmfmac`, NetworkManager-managed, associated to `Merica` on 5 GHz channel 40. Signal was 87/100 (NetworkManager) and RX signal ~-42 dBm at inspection.
- Active Wi-Fi profile `netplan-wlan0-Merica` has `802-11-wireless.powersave: 0 (default)`, **not an explicit off setting**. Its actual runtime state is unverified because `iw` is not installed. Do not assume the default causes the dropouts.
- Current connection activation timestamp from `nmcli`: **2026-11-07 11:01:54 EST**. The X session log says `up: No network connection - polling...` at ~11:01:51. **User later clarified that they manually closed the kiosk to access the desktop and reconnect Wi-Fi**. This timestamp records **manual recovery**, not an independently observed spontaneous disconnect or reconnect. The reason Wi-Fi was offline beforehand remains unproven.
- NetworkManager and `iot-discovery.service` are both active. Local `https://127.0.0.1:8080/health` returned healthy; Pi had ~7 GB available RAM and 78 GB free storage; SSH and ICMP worked during diagnosis.
- `/home/iotuser/.config/labwc/autostart` launches `/home/iotuser/.local/bin/iot-kiosk.sh` once per compositor session. The launcher exits after Chromium quits. **User explicitly confirms Chromium was manually closed to recover Wi-Fi**, so its absence was **expected**, not a proven crash. The intentional escape to the desktop is important; do not introduce an auto-restart loop that prevents manual intervention.
- Raspberry Pi panel's xsession log contains `sh: 1: iw: not found`. This by itself does not prove a Wi-Fi connection fault.
- No Docker binary was found on the Pi. Repository checkout is `feature/vendor-cloud-provider-framework-v36` at `0f6a6de`. Preserve untracked `gstshark_2026-10-03_21:23:52/` and `hailort.log`.
- `iotuser` is in sudo group but does **not** have noninteractive sudo; `journalctl -b -u NetworkManager` was denied and `sudo -n ...` required password. Do not try to bypass this.

## Priorities before Home Assistant

1. **Obtain root-readable network log around 2026-11-07 11:01:51 EST**. User should run in their Pi terminal (password typed locally, never shared):
   ```bash
   sudo journalctl -b -u NetworkManager -u wpa_supplicant --since '2026-11-07 10:50:00' --until '2026-11-07 11:10:00' --no-pager
   sudo journalctl -k -b --since '2026-11-07 10:50:00' --until '2026-11-07 11:10:00' --no-pager | grep -Ei 'wlan0|brcmfmac|deauth|disconn|firmware|under.voltage|thrott'
   ```
   Compare authentication/roaming, AP deauth reasons, DHCP renewal, driver reset, power issues. Do not change AP settings yet.
2. **Wi-Fi power-save A/B test only after confirming the failure mode and arranging local console recovery.** From local console (not sole remote SSH path), run `sudo raspi-config` -> Advanced Options -> WLAN Power Save -> **No**. This writes `/etc/NetworkManager/conf.d/default-wifi-powersave-off.conf` with `[connection]\nwifi.powersave = 2`. Observe whether another disconnect occurs after an idle period. Preserve rollback instructions: remove the file using the same raspi-config menu (enable), then recheck. Raspberry Pi documents the performance/power trade-off and cautions that this is an advanced setting.
3. **Kiosk behavior: no repair indicated from the available evidence.** The user needs to be able to close the browser deliberately for Wi-Fi settings; preserve one-shot exit. A watchdog was briefly installed and launched remotely on 2026-11-07, then **fully reverted** after the clarification. The original launcher and file backup remain; transient `project-iot-kiosk-recovery.service` is inactive. If later requesting crash recovery, design an obvious on-screen/physical `Exit to desktop` that is not automatically relaunched.
4. **Post-fix evidence:** leave screen idle for the usual failure window; test active Wi-Fi, remote ping/SSH, HA/Project IoT dashboard, browser process and app health independently. Document exact failure start and AP BSSID if recurring.
5. **Home Assistant Phase 1** only after Wi-Fi and kiosk are stable. Current Pi has sufficient **observed** memory/storage for a cautious pilot; still need CPU, backup/restore and Docker check.

## Safety

Do not remotely restart NetworkManager, disconnect/reconnect wlan0, change wireless SSID/authentication, or reboot while Wi-Fi is the only management path. Closing Chromium was intentional, not a crash; do not conflate the two. The 10:50–11:10 journal window only captured the manual reconnection, so collect an **earlier window spanning the actual idle outage** before claiming a root cause. Keep existing Project IoT service and its live control policy untouched.

## References

- Raspberry Pi WLAN power saving: https://www.raspberrypi.com/documentation/computers/configuration.html
- NetworkManager powersave values: https://networkmanager.pages.freedesktop.org/NetworkManager/NetworkManager/settings-802-11-wireless.html
