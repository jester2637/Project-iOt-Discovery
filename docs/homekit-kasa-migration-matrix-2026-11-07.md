# Project IoT — Kasa to Home Assistant migration matrix
**Live inventory snapshot:** November 7, 2026.  
**Sources:** Project IoT authenticated Kasa inventory/REST control-inventory; Home Assistant native entity/device/config registries; user's previous Office control test.  
**Status updated 2026-11-07 ~17:25 ET:** All **19 of 19** Project IoT Kasa devices are now registered in Home Assistant through the native TP-Link integration, each matched to Project IoT by **exact full MAC address**. The last device, Upstairs Hallway Lights KS230 (`192.168.99.126`), is now native as `light.hallway_upstairs_hallway_lights_2`. All 19 native primary controls have readable stored states. Parallel read-only comparison of the 16 non-motion devices showed **16/16 native-vs-SmartThings on/off matches**, though some recorder samples were ~50 minutes old. This does **not** prove each physical load or dimming function has been exercised. The Office physical Siri path was separately user-confirmed.

**Dashboard update:** The Home Assistant `Project IoT` dashboard has six views, including **Local Kasa Test** (`/project-iot/local-kasa`) displaying all **16 native non-motion** controls. Quick/Downstairs/Upstairs have now been migrated to the native entities for those 16 loads, with the previous dashboard YAML backed up on the Pi. No physical device state changes occurred during the dashboard migration; SmartThings remains installed as fallback, and the HomeKit allowlist and Pi kiosk are unchanged.

## Routing policy

- HA's existing **SmartThings** entities remain installed for fallback/other devices and any existing automations, but Quick/Downstairs/Upstairs dashboard Kasa tiles now address native local TP-Link controls. No SmartThings integration or cloud connectivity was disabled.
- The first user-validated **native local TP-Link** HA integration is **Office HS200**, IP `192.168.99.107`, MAC `48:22:54:2e:65:95`, entity `switch.office_office`. Physical toggle and HomeKit/Siri operation user-confirmed.
- HomeKit YAML is a strict include-only allowlist of **Office**, the three physically verified dimmers, and the harmless virtual test helper, staged for HA restart as detailed below. Do **not** broadly export all SmartThings devices merely because they exist in Home Assistant.
- Native TP-Link device onboarding is through Home Assistant's integration UI/config flow and often requires account authentication. Do not inject credentials into source code, write HA's `.storage` registry directly, or assume adding one device imports all others.
- Each new device: verify manufacturer/model/IP/**full MAC**; confirm real on/off or dimming operation; identify precise HA entity ID; de-duplicate old SmartThings dashboard entity before replacing; then request allowlist approval for Siri/Apple Home.
- For KS200M motion switches, avoid disabling motion behavior or automations during migration. Their HA SmartThings IDs are ambiguous until physically verified.

## Current 19 Kasa targets

| Area / name in Project IoT | Model | LAN IP | Currently known Home Assistant SmartThings entity | Native TP-Link / next action |
|---|---|---|---|---|
| Office | HS200 | `192.168.99.107` | `switch.office_conners_room` | **Accepted:** `switch.office_office` (native, in HomeKit) |
| Master Bedroom Spotlight Dimmer | HS220 | `192.168.99.58` | `light.master_bedroom_master_bedroom_dimmer` (name differs) | `light.master_bedroom_master_bedroom_spotlight_dimmer` — native registered, physical dimming test pending |
| Upstairs Hallway Lights | KS230 | `192.168.99.126` | `light.hallway_upstairs_hallway_lights` | `light.hallway_upstairs_hallway_lights_2` — native registered, MAC verified; physical dimming test pending |
| Stairs | KS230 | `192.168.99.170` | `light.stairs_stairs` | `light.stairs_stairs_2` — native registered, physical dimming test pending |
| Front Door Dimmer | KS230 | `192.168.99.147` | `light.hallway_first_floor_front_door_dimmer` | `light.hallway_first_floor_front_door_dimmer_2` — native registered, physical dimming test pending |
| Laundry Room Dimmer | KS230 | `192.168.99.6` | `light.laundry_room_laundry_room_dimmer` | `light.laundry_room_laundry_room_dimmer_2` — native registered, physical dimming test pending |
| Above Coffee Bar (Recessed) | HS200 | `192.168.99.98` | `switch.living_room_above_coffee_bar_recessed` | `switch.living_room_above_coffee_bar_recessed_2` — native registered |
| Coffee Bar Cabinets | HS200 | `192.168.99.201` | `switch.living_room_coffee_bar_cabinets` | `switch.living_room_coffee_bar_cabinets_2` — native registered |
| Entryway Cutout | HS200 | `192.168.99.15` | `switch.hallway_first_floor_entryway_cutout` | `switch.hallway_first_floor_entryway_cutout_2` — native registered |
| Island Lights | HS200 | `192.168.99.133` | `switch.kitchen_island_lights` | `switch.kitchen_island_lights_2` — native registered |
| Kitchen Flood Lights (Recessed) | HS200 | `192.168.99.157` | `switch.kitchen_kitchen_flood_lights_recessed` | `switch.kitchen_kitchen_flood_lights_recessed_2` — native registered |
| Living Room Fan | HS200 | `192.168.99.37` | `switch.living_room_living_room_fan` | `switch.living_room_living_room_fan_2` — native registered |
| Living Room Flood Lights | HS200 | `192.168.99.53` | `switch.living_room_living_room_flood_lights` | `switch.living_room_living_room_flood_lights_2` — native registered |
| Master Fan | HS200 | `192.168.99.171` | `switch.master_bedroom_master_fan` | `switch.master_bedroom_master_fan_2` — native registered |
| Upper Cabinet Lighting | HS200 | `192.168.99.104` | `switch.kitchen_upper_cabinet_lighting` | `switch.kitchen_upper_cabinet_lighting_2` — native registered |
| Upstairs Loft Fan | HS200 | `192.168.99.181` | `switch.loft_upstairs_loft_fan` | `switch.loft_upstairs_loft_fan_2` — native registered |
| Half-Bathroom | KS200M | `192.168.99.153` | Unconfirmed; generic SmartThings entity `switch.tp_link_smart_switch_3e00` is a suffix match | `switch.first_floor_half_bathroom_half_bathroom` — native registered; motion behavior assessment pending |
| Master Closet | KS200M | `192.168.99.105` | Unconfirmed; generic SmartThings entity `switch.tp_link_smart_switch_36e9` is a suffix match | `switch.master_bedroom_master_closet` — native registered; motion behavior assessment pending |
| Master Bathroom Motion | KS200M | `192.168.99.134` | Unconfirmed; generic SmartThings entity `switch.tp_link_smart_switch_c3b4` is a suffix match | `switch.master_bedroom_master_bathroom_motion` — native registered; motion behavior assessment pending |

**Important:** The SmartThings mappings in this list are *candidate label matches*, not cryptographically verified MAC-to-cloud identifiers; verify with native TP-Link model/MAC and physical operation before switching source.

## Dashboard deployment

- A six-view built-in Home Assistant YAML dashboard is active as `deploy/home-assistant/project-iot-dashboard.yaml`: Quick, Downstairs, Upstairs, Media, Project IoT diagnostics, Local Kasa Test.
- **All 16 non-motion Kasa lights and fan switches** in Quick/Downstairs/Upstairs now use MAC-matched native TP-Link entities. A separate **Local Kasa Test** view includes all 16 for one-by-one physical testing; three KS200M motion switches are intentionally excluded from these test controls.
- It does **not** change HomeKit exports, does not require custom JavaScript or a new web app, and does not replace the existing Home Assistant Overview dashboard.
- Registered as `lovelace.dashboards.project-iot` in `configuration.yaml`, deployed to `/config/project-iot-dashboard.yaml`.
- Home Assistant was restarted by the owner to activate the original dashboard. Subsequent YAML dashboard view changes were deployed without restarting the running container. User confirmed dashboard access; Pi's original Chromium kiosk remains untouched.
- Avoid any static user token or password in the kiosk URL. Preserve browser exit to desktop to recover Wi-Fi manually.

## Next migration batches

**Batch 1:** Master Bedroom HS220, Stairs KS230, and Upstairs Hallway KS230 now all have native entities and MAC matching. Verify physical dimming and load response when convenient; all three are present in Local Kasa Test.

**Batch 2:** All other non-motion HS200 and KS230 devices are now backed by native entities in the main room dashboards. Their local states matched the retained SmartThings entities in a read-only recorder comparison. Carry out one-by-one physical confirmation and retain SmartThings for rollback until proven stable; no actual switching occurred during this configuration change.

**Batch 3:** The three KS200M motion-aware switches are now registered natively with full MAC match, but are excluded from the testing view pending verification of automation implications. Avoid bulk switch toggles or importing other physical devices by ambiguous display name.

**Batch 4:** Explicit Apple Home exposure approvals per verified local entity, one room at a time. Changing HomeKit `entity_id` may cause accessory room/scene assignments to reset; never reset or re-pair entire bridge casually.

## Status / risk summary

- Office native Siri path: **accepted**. Three additional dimmers staged for Siri; **Home Assistant restart and Apple Home/Siri verification complete** (owner confirmed Nov 8).
- Entire-home dashboard: **active, user accessed it; six views**.
- **19/19** Kasa native integrations connected and MAC-matched; 16 non-motion controls now used in room dashboard and available in Local Kasa Test. Three KS200M devices registered but excluded from controls pending motion behavior review.
- Home Assistant standard Overview: preserved.
- Project IoT systemd discovery, MCP and special control approval policy: preserved.
- Raspberry Pi Wi-Fi reliability problem: known and intentionally deferred by owner.

## HomeKit staged three-dimmer expansion (2026-11-07 ~17:33 ET)

User has confirmed **physical on/off and brightness** for Master Bedroom Spotlight (HS220), Stairs (KS230), and Upstairs Hallway Lights (KS230). Each has a native HA `tplink` entity, a matching full device MAC, and reports usable state.

The existing paired `Project IoT Bridge` on HAP port `21063` now has an **active, user-tested** strict five-entity allowlist:

- `input_boolean.project_iot_bridge_test` (virtual helper)
- `switch.office_office` (previously user-verified Office HS200)
- `light.master_bedroom_master_bedroom_spotlight_dimmer` (Master Bedroom Spotlight)
- `light.stairs_stairs_2` (Stairs)
- `light.hallway_upstairs_hallway_lights_2` (Upstairs Hallway Lights)

The user-side elevation gate is a guarded restart script (no other HomeKit/SmartThings changes):

```sh
sudo sh /home/iotuser/project-iot-homekit/deploy/home-assistant/activate-verified-dimmers.sh
```

It validates the exact HA allowlist against the enabled registry, runs the Home Assistant full configuration check inside the existing container, restarts only Home Assistant, then checks HA HTTP, HAP listening, and Project IoT service health. The owner completed this step and confirmed all three new dimmers work with Siri (Nov 8, 2026). Existing bridge pairing must not be deleted/repaired. Previous live YAML was backed up at `config/configuration.yaml.pre-three-dimmers-20261107.bak`.

The other 12 standard Kasa controls and all three motion-aware KS200M controls are **not exported to HomeKit**; those only have HA/dashboard local access until individually verified.

## Native room-dashboard migration rollback

- Source YAML: `deploy/home-assistant/project-iot-dashboard.yaml`.
- Deployed only after validator confirmed exactly **16 native non-motion Kasa** primaries, all at HA `platform=tplink`; all 24 distinct dashboard entity IDs registered/enabled.
- Previous live dashboard preserved at `deploy/home-assistant/config/project-iot-dashboard.yaml.pre-local-room-migration-20261107.bak` on the Pi.
- To roll back the room dashboard without touching HomeKit or HA integrations, copy that backup to `deploy/home-assistant/config/project-iot-dashboard.yaml` and refresh the browser; this ordinarily requires no elevated access or Home Assistant restart.
- Retained old SmartThings entity names are not deleted from the registry or integrations. No automations migrated automatically.
- **Do not add** the three motion-sensitive KS200M devices to broad Kasa bulk-toggle scripts; review motion controls first.

## Next Siri expansion gate (2026-11-08)

Current HomeKit acceptance: four **physically verified** Kasa accessories (Office plus Master Bedroom Spotlight, Stairs and Upstairs Hallway). The virtual HomeKit test helper is retained. **No other Kasa controls are exported to Apple Home.**

Remaining 12 non-motion local Kasa controls require individual physical verification before Apple Home export. Recommended next **five-device** batch (simple on/off loads):

| Name to test | Native HA entity |
|---|---|
| Island Lights | `switch.kitchen_island_lights_2` |
| Kitchen Flood Lights | `switch.kitchen_kitchen_flood_lights_recessed_2` |
| Upper Cabinet Lighting | `switch.kitchen_upper_cabinet_lighting_2` |
| Living Room Flood Lights | `switch.living_room_living_room_flood_lights_2` |
| Coffee Bar Cabinets | `switch.living_room_coffee_bar_cabinets_2` |

Use the Home Assistant custom dashboard **Local Kasa Test** tab to toggle each **on/off**, visually confirm that the correct load responds, and check that unrelated lights/fans do not respond. Do not run unattended bulk toggles. Once user confirms, prepare a **separate guarded allowlist update** retaining all current HomeKit accessories; require elevated owner restart and Siri acceptance. No new physical devices auto-exported by this document.

Three KS200M motion switches remain excluded pending inspection of their onboard motion-sensor behavior and any Kasa/SmartThings routines; do not toggle their `*_motion_sensor` enable switches without explicit authorization.

Pi reliability remains a separate deferred issue: Nov 7 evening HA log recorded transient loss of native Kasa device connectivity via Pi Wi-Fi `wlan0`, though all four Siri devices responded on Nov 8 morning. No Wi-Fi changes were made in this rollout.
