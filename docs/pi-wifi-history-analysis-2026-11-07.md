# Raspberry Pi 5 Wi-Fi instability — analysis of full journal history
**Observed:** 2026-11-07 (America/New_York)  
**Source:** Local `/home/iotuser/pi-wifi-history.log` (6.2 MB, 49,601 lines), user-collected `sudo journalctl -b -u NetworkManager -u wpa_supplicant --until '2026-11-07 11:01:50'`. The log contains October 28–November 6 Wi-Fi activity. The 11:01:54 reconnect on Nov 7 was manually initiated by the user after intentionally closing the Chromium kiosk; it is **not** a spontaneous recovery.

## Observed totals (parsed from complete log)

| Signal | Count |
|---|---:|
| `wlan0: CTRL-EVENT-DISCONNECTED` | **907** |
| `reason=34` (802.11 missing ACKs) | **711** |
| `reason=3` | **98** |
| `reason=1` | **82** |
| `reason=6` | 8 |
| `reason=15` | 4 |
| `reason=0` | 3 |
| `reason=7` | 1 |
| `WNM: Disassociation Imminent - Disassociation Timer 1` | **437** |
| `CTRL-EVENT-ASSOC-REJECT status_code=16` | **455** |
| `Trying to associate ... freq=5200 MHz` | 1,481 |
| `Trying to associate ... freq=2442 MHz` | 647 |
| NetworkManager `state is now DISCONNECTED` | **31** |
| `4-Way Handshake failed` / `WRONG_KEY` / terminal `no-secrets` | **1** each, Nov 6 04:21 EST |

Disconnect events by day: Oct 28 (214), Oct 29 (219), Oct 30 (68), Nov 1 (7), Nov 2 (131), Nov 3 (65), Nov 4 (109), Nov 5 (61), Nov 6 (33). Counts are **events, not unique sustained outages**, and do not by themselves establish client vs AP fault.

## Decisive terminal sequence (Nov 6 04:19–04:21 EST)

1. Disconnected from a 5 GHz access point with reason 34.
2. Rapidly associated with another radio advertising the same `Merica` SSID on 2.4 GHz, received `WNM: Disassociation Imminent - Disassociation Timer 1` then roamed back to 5 GHz.
3. At 04:20:59, disconnected from 5 GHz again, reason 34, then attempted 2.4 GHz.
4. At **04:21:00**, 2.4 GHz WPA 4-way handshake failed and `wpa_supplicant` temporarily disabled the SSID with `reason=WRONG_KEY`. NetworkManager requested new credentials but no interactive secrets agent was available (`reason=no-secrets`) and entered `DISCONNECTED`.
5. The user manually reconnected at ~11:01:54 on Nov 7, using the same stored profile; successful WPA2/CCMP association and DHCP prove it is **not simply a permanently incorrect password**.

## Configuration check

- Debian 13 on Pi 5, Broadcom `brcmfmac`, NetworkManager `netplan-wlan0-Merica`, on Wi-Fi `192.168.99.129`.
- Current connection: **5 GHz channel 40, WPA2**, RSSI reported as 87/100, NetworkManager state connected.
- NetworkManager profile: `802-11-wireless.band` unset, `802-11-wireless.bssid` unset, `wifi-security.key-mgmt=wpa-psk`, `802-11-wireless.powersave=0 (default)`, autoconnect yes.
- The profile can roam between different 5 GHz APs **and** 2.4 GHz radios under `Merica`; the full log confirms it is doing so.
- No `iw` binary installed, so runtime Wi-Fi power-save is still **not verified**. Do not claim that setting is the root cause.

## Interpretation

**High confidence:** recurring Wi-Fi link-layer and access-point transition problems are causing the instability. `reason=34` means repeated unacknowledged frames; `WNM: Disassociation Imminent` means the infrastructure is explicitly pushing the client to transition. Other associations are rejected and one finally fails WPA handshake, causing unattended reconnection to fail.

**Likely contributing possibilities:** aggressive mesh steering/802.11v behavior, interference or failing ACKs despite currently good RSSI, radio/firmware interaction, and power management. Evidence does **not** prove a particular AP's firmware is defective, a permanently wrong password, or any bug in the Project IoT web dashboard.

## Remediation order (gated)

1. **Preferred: Ethernet.** If physical wiring to the nearest router/satellite/switch is possible, connect Pi 5 `eth0` with wired link first, then verify DHCP, gateway, remote SSH and Project IoT `/health`; prefer Ethernet for the always-on Home Assistant + HomeKit Bridge server. Keep Wi-Fi as fallback at first. Do not disable `wlan0` until confirmed wired path and persistent addressing. HomeKit mDNS across segments must later be validated.
2. **If Wi-Fi is mandatory:** inspect the actual access-point hardware and firmware and the Pi's neighboring APs; gather AP-side deauth/steering/RF metrics for Pi MAC and corresponding timestamps. Verify the mesh's fast roaming/BSS transition settings **exist on this exact firmware**; some Orbi AX revisions lack a fast roaming toggle. Avoid global AP changes during household use.
3. **Controlled radio experiment:** with physical console available, preserve `nmcli connection show` (without secrets), backup Netplan/NetworkManager config, then test a Pi-only restriction to **one band** via NetworkManager's `802-11-wireless.band` option, or an approved dedicated AP/SSID. Note: restricting band alone does not prevent roaming between same-band APs. **Do not pin BSSID casually**; losing that AP may strand the Pi remotely. Document rollback and confirm management path before applying.
4. **Power-saving A/B test** after/alongside above if issues remain; explicitly disable Pi Wi-Fi power save with approved local console change, monitor events again. Not the sole verified cause.
5. **Measure acceptance:** after normal idle interval plus overnight, zero sustained management outages and no `DISCONNECTED/no-secrets` states. Record reason-34 and WNM rates, latency, SSH reachability and dashboard, and compare to baseline; go back if increased.
6. Do **not** reinstall Raspberry Pi OS or blame Chromium solely from these logs. No router or Wi-Fi changes have been made remotely during this analysis.

## References

- NETGEAR code 34 missing acknowledgments: https://kb.netgear.com/000068418/I-cannot-connect-to-the-WiFi-network-and-get-an-error-code-What-does-the-code-mean
- Cisco 802.11v disassociation-imminent explanation: https://www.cisco.com/en/us/support/docs/wireless-mobility/wireless-lan-wlan/201015-802-11v-Basic-Service-Set-BSS-on-AireO.html
- NetworkManager `802-11-wireless.band` / `bssid` behavior: https://www.networkmanager.dev/docs/api/latest/nm-settings-nmcli.html
- NETGEAR Orbi unified SSID / band steering: https://kb.netgear.com/31214/Why-is-my-Orbi-broadcasting-only-one-network
