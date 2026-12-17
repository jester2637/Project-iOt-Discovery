# Project IoT — Apple Home / Siri / Home Assistant Roadmap
**Status:** Proposed; no physical-device writes or appliance changes authorized by this document  
**Updated:** 2026-11-07  
**Target:** Raspberry Pi 5, existing Project IoT discovery appliance + local touchscreen  
**Source baseline:** `feature/vendor-cloud-provider-framework-v36`; validate against the actual live Pi before deployment.

## 1. North star

Avoid rebuilding generic smart-home control surfaces. Let **Home Assistant** own everyday integrations, entities, scenes and automations, with **HomeKit Bridge** presenting an explicitly selected subset to **Apple Home**. Let **HomePod / Siri** and **Apple HomeView** provide voice/Apple UI; let the **Pi touchscreen** present a native Home Assistant dashboard. Preserve **Project IoT** for network/device discovery, inventory, evidence-backed identity, diagnostics, specialized control workflows and its AI-agnostic MCP API.

```text
HomePod/Siri · HomeView · iPhone/Apple Home
                  |
         HomeKit protocol / LAN
                  |
     Home Assistant HomeKit Bridge
                  |
     Home Assistant entities + integrations <---- Pi touchscreen (HA dashboard)
                  |
        Native device protocols
                  |
      Kasa lights/switches, selected TV and other low-risk devices

Project IoT (parallel service on Pi)
  discovery | registry | diagnostics | specialized safe-control | REST/MCP
  -- phase 6: read-only HA status/identity cross-reference as needed
```

**Important:** A HomePod is the voice interface / Apple Home hub, not the execution backend for unsupported Kasa devices. Home Assistant issues routine hardware commands. HomeKit Bridge **does not** enforce Project IoT's operator confirmations, grants or short control leases. Never treat Home Assistant as a shortcut around those protections.

## 2. Hosting decision (commit at Gate 0)

**Preferred (A): Keep the existing Pi 5 Raspberry Pi OS installation.**
- Run Home Assistant **Container** under Docker Compose with host networking for mDNS.
- Preserve the existing Project IoT systemd service and Python venv separately.
- Eventually switch the touchscreen browser's normal landing page to Home Assistant, retaining a Project IoT diagnostics link.
- Keep the Hailo peripheral/driver and other Project IoT requirements accessible on host Linux.
- Trade-off: own Linux/Docker lifecycle, updates, backup and integrations that need separate sidecar services. No Home Assistant OS Supervisor / add-on store.

**Fallback (B): Clean-build the same Pi only after backups and a written recovery plan.**
- Prefer a reliable SSD/NVMe if current storage is unreliable or heavily write-worn.
- Install Raspberry Pi OS 64-bit **Desktop** if this same Pi directly drives the touchscreen/browser kiosk, otherwise Lite plus an intentionally designed display client.
- Restore Project IoT + credentials/permissions/certificates/DB, get its existing tests and discovery passing, *then* install Home Assistant Container.
- Don't use Home Assistant OS directly on this single Pi if we still require the custom Project IoT Python/systemd/Hailo stack; HAOS is optimized as a dedicated appliance and would force additional custom add-on/container plumbing.
- If managed HAOS add-ons, straightforward Thread/Z-Wave workflows or independent fault domains become priorities, consider **a second Pi/mini PC with HAOS** and leave Project IoT on the existing Pi.

### Gate 0 — objective trigger for a fresh installation
Only choose B if any of the following justify the risk: unrepairable OS/service corruption; incompatible system libraries/drivers; unreliable microSD/SSD; major storage shortage; untenable resource contention; or no reproducible deployment/rollback route. Otherwise A is the lower-risk and quicker route. A failure in a proposed integration is **not** by itself a reason to erase the Pi.

## 3. Phase plan (gated, no production rollout until accepted)

| Phase | Deliverables | Exit / acceptance gate |
|---|---|---|
| **0. Inventory and baseline** | Inspect live Pi OS/arch, available RAM/storage, active systemd services, touch/kiosk, Docker status, USB/Hailo devices, existing ports, IP/VLAN/mDNS, Apple hub model, actual Kasa/TV SKUs; save baseline metrics and current config/commit. | Written compatibility matrix and decision A/B; known baseline health + working touchscreen/device controls. |
| **1. Recovery first** | Consistent SQLite backup, service env/secrets/certs and HomeKit pairing-state strategy, repository commit, OS/storage image or tested restore to spare media, rollback checklist. | Demonstrated ability to restore Project IoT; do **not** wipe or deploy before this gate. |
| **2. Home Assistant foundation** | Docker Engine + Compose if not present; pinned reviewed image version in deployment lockfile; HA Container with persistent `/config`, host networking, local-only admin; backups/health/restart config. | HA reachable on LAN TCP 8123; Project IoT still healthy on its existing endpoint; no clashing TCP 8123/21063 or UDP 5353/mDNS service. |
| **3. HomeKit bridge pilot** | Configure a single dedicated, include-only HomeKit Bridge; pair it in Apple Home; expose exactly one harmless HA virtual test entity. | Home app and Siri can toggle test entity; restart and device power cycles preserve pairing; no unintended Home entities visible. |
| **4. Physical device canaries** | Integrate **one low-risk Kasa office light** directly into HA with local protocol/required TP-Link auth; map entity to correct real device; add to HomeKit allowlist. Then one dimmer, then remaining confirmed devices by category. | Apple Home, Siri, and HA UI issue one command and report matching state; physical wall switch state reconciles; no command loops, stale aliases, duplication or unauthorized devices. |
| **5. Touchscreen UX** | Build room-oriented HA dashboard (lights, dimmers, TVs, scenes/status), large targets, loading/error states; use a restricted HA display user; switch existing kiosk start URL only after screenshot/touch validation. | Touch UI usable, survives reboot, no double taps/misfires; Project IoT diagnostics one tap away; no kiosk credentials in Git. |
| **6. Project IoT coexistence** | Formalize ownership: HA routines vs Project IoT discovery, auditing, specialty safe-controls. Optional **read-only** cross-reference with HA entities; no automatic device merges, credential duplication or grants. | Independent Project IoT tests, discovery and MCP pass; killing HA leaves Project IoT healthy and vice versa; no unauthorized Project IoT writes. |
| **7. Expand and harden** | TVs as required per-entity **HomeKit accessory mode**, if supported (skip already natively exposed TVs); per-room scenes, user roles, backup/restore, local DNS/IP reservations, update window, observability. Add Thread/Zigbee only with an explicit radio/controller design. | Restore test, failover/reboot tests, household acceptance and Apple HomeView compatibility check on real hardware after launch. |
| **8. Operate & hand off** | Final architecture + asset inventory, admin/recovery runbook, privacy policy, onboarding process for each new device, diagnostics endpoints and test matrix. | Household can use Siri + touchscreen with Project IoT services preserved and documented. |

## 4. Physical-device onboarding matrix

Start with **measured live inventory**, not a guessed aggregate count. For each discovered physical device record:
- Stable Project IoT device ID and network identity evidence (not name alone); make/model/firmware; area/room; current controller and native Apple Home/Matter pairing status.
- Home Assistant integration and entity ID; supported features (on/off, brightness, RGB, power, media); local/cloud dependency; local read/write tests.
- Explicit `homekit_export_approved` decision, with approver and rationale; double pairing/duplicate accessory check.
- Risk class: **pilot-approved low-risk** (lights/dimmers) vs **manual review** (TVs, cameras) vs **excluded pending separate hazard analysis** (locks, garage doors, alarms, high-power outlets, safety/security actuators).

**Kasa:** use Home Assistant's TP-Link Smart Home integration. Newer Kasa models may require the user's TP-Link cloud credentials to authenticate *local* API calls, or enabling third-party compatibility. Store secrets only in HA's protected config. If a device fails read-after-write or availability checks, stop at that SKU; no mass rollout.

**TVs:** If LG/Samsung TV is already available natively in Apple Home, do not add a duplicate bridge copy. Home Assistant `media_player` entities identified as TV or receiver typically require HomeKit **accessory mode**, one entity per accessory, separate pairing.

**Cameras:** later phase only; privacy/camera stream capabilities vary; no implicit stream exposure. Project IoT camera discovery does not grant an HA camera integration authority.

## 5. Network and security design

- Home Assistant Container `network_mode: host` supports local discovery; verify address/port conflicts and interface selection first.
- Apple devices, Pi and bridged endpoints need working mDNS/DNS-SD (UDP 5353) plus unicast HomeKit TCP (default 21063) and device-specific LAN reachability. Respect existing VLAN boundaries; do not indiscriminately bridge multicast or flatten VLANs.
- Home Assistant UI/API normally TCP 8123. Local admin only initially. **Never forward 8123 or Project IoT 8080 to WAN**, and don't use a public reverse proxy until threat model + authentication are reviewed.
- No global, automatic HomeKit export; Home Assistant defaults can be broad if filters are omitted. Only **explicit `include_entities`**.
- Use dedicated user for Pi display; MFA/appropriate access for household administrators; no credentials, QR pairing codes or backups committed to Git.
- Keep stable Apple Home entity identifiers where practical; changing HomeKit accessory identities can break scenes and pairings.
- Beware simultaneous HA and Project IoT writes: Project IoT physical-control policy and grants protect **only Project IoT endpoints**, not HA. Define exclusive ownership of routine actions. No two automation engines racing on the same devices.
- Apple Home/Siri voice and remote availability are products of the Apple hub/network/environment; do not assume all commands work offline. Validate offline and degraded connectivity explicitly.
- No requirement to purchase a HomeView for initial pilot: an already configured Apple Home on iPhone and a compatible HomePod provide the test surface. Validate HomeView when physically available.

## 6. Baseline acceptance tests (record evidence)
1. **Pre-deploy baseline:** Project IoT health and device count, touchscreen touch behavior, existing canary on/off and state, running process/port inventory, DB integrity, CPU/RAM/disk.
2. **Parallel-service safety:** start/restart HA; verify Project IoT endpoints and read/write canary behavior unchanged.
3. **Pairing:** add only HA virtual test entity to Apple Home; toggle from iPhone and Siri; no physical side effects.
4. **Local Kasa canary:** test 10 on/off cycles (allow human to control test), state sync after wall-switch changes, dimmer level when applicable; account for rate limiting, never operate hazards.
5. **Network degradation:** LAN-only test, HomePod temporarily unavailable, Pi reboot, Kasa power loss/recovery, mDNS cache expiry, credential failure; capture exact failure states.
6. **Dashboard:** both tap and mouse control, no stuck overlays, no sensitive settings exposed to limited display user; Project IoT diagnostics accessible.
7. **Restore:** stop HA and confirm Project IoT unchanged; restore Home Assistant config/pairing state and/or appliance backup to spare media when possible; record final recovery procedure.

## 7. Immediate work order (next execution session)

- [ ] Collect **live Pi** preflight output: `uname -a; cat /etc/os-release; free -h; df -h; docker --version; docker compose version; systemctl status iot-discovery` and a port inventory.
- [ ] Confirm whether the Hailo kit and touchscreen use Pi-specific drivers/configuration that a clean reinstall would disrupt.
- [ ] Obtain **consistent database and secrets backup** plus storage/OS rollback; never expose the credentials in chat or Git.
- [ ] Document specific **HomePod / iPhone / HomeView** roles and verify Home hub pairing from Apple Home settings.
- [ ] Decide A vs B; default A absent objective blockers.
- [ ] Produce an opt-in Compose file and include-only HA HomeKit template; do not change live UI or write to devices.
- [ ] Pilot the harmless virtual HomeKit switch; promote exactly one physical Kasa canary only with verified local state/permissions.
- [ ] Validate dashboard layout on the actual touch panel; then switch its kiosk URL.

## 8. Definition of done / non-goals

**Done:** Household can issue Siri commands and tap the Pi to operate supported low-risk home devices, with consistent states, preserved Project IoT discovery/MCP, minimal duplicate development, private configs and documented recovery.

**Not required for V1:** rewriting Kasa or TV drivers; reimplementing voice/STT/TTS; a new proprietary dashboard; replacing every existing device; moving every Project IoT control surface into HA; exposing high-risk actuators; a mandatory RPi reinstall; mandatory Apple HomeView purchase.

## 9. References

- Home Assistant installation types: https://www.home-assistant.io/installation/
- Home Assistant Container: https://www.home-assistant.io/installation/linux
- HomeKit Bridge / filter / accessory mode: https://www.home-assistant.io/integrations/homekit/
- TP-Link Smart Home integration: https://www.home-assistant.io/integrations/tplink/
- Apple HomeView announcement (2026-10-13): https://www.apple.com/newsroom/2026/10/meet-apple-homeview-a-new-way-to-enjoy-entertainment-and-manage-the-home/
