# Project IoT — Kasa to Home Assistant migration matrix
**Live inventory snapshot:** November 7, 2026.  
**Sources:** Project IoT authenticated Kasa inventory/REST control-inventory; Home Assistant native entity/device/config registries; user's previous Office control test.  
**Status:** Inventory & dashboard coverage. **Do not mistake a registry match for proof of physical operation.**

## Routing policy

- HA's existing **SmartThings** entities remain available for immediate room dashboard controls. Existing cloud connectivity is retained until individually replaced.
- One **native local TP-Link** HA integration is currently installed: **Office HS200**, IP `192.168.99.107`, MAC `48:22:54:2e:65:95`, entity `switch.office_office`. Physical toggle and HomeKit/Siri operation user-confirmed.
- HomeKit YAML is a strict include-only allowlist of **Office** and the harmless virtual test helper. Do **not** broadly export all SmartThings devices merely because they exist in Home Assistant.
- Native TP-Link device onboarding is through Home Assistant's integration UI/config flow and often requires account authentication. Do not inject credentials into source code, write HA's `.storage` registry directly, or assume adding one device imports all others.
- Each new device: verify manufacturer/model/IP/**full MAC**; confirm real on/off or dimming operation; identify precise HA entity ID; de-duplicate old SmartThings dashboard entity before replacing; then request allowlist approval for Siri/Apple Home.
- For KS200M motion switches, avoid disabling motion behavior or automations during migration. Their HA SmartThings IDs are ambiguous until physically verified.

## Current 19 Kasa targets

| Area / name in Project IoT | Model | LAN IP | Currently known Home Assistant SmartThings entity | Native TP-Link / next action |
|---|---|---|---|---|
| Office | HS200 | `192.168.99.107` | `switch.office_conners_room` | **Accepted:** `switch.office_office` (native, in HomeKit) |
| Master Bedroom Spotlight Dimmer | HS220 | `192.168.99.58` | `light.master_bedroom_master_bedroom_dimmer` (name differs) | **Auto-discovered** as `6D5F HS220` per UI; verify complete MAC and brightness |
| Upstairs Hallway Lights | KS230 | `192.168.99.126` | `light.hallway_upstairs_hallway_lights` | **Auto-discovered** as `236E KS230`; verify full MAC and dimming |
| Stairs | KS230 | `192.168.99.170` | `light.stairs_stairs` | **Auto-discovered** as `2F70 KS230`; verify full MAC and dimming |
| Front Door Dimmer | KS230 | `192.168.99.147` | `light.hallway_first_floor_front_door_dimmer` | Manual add by host if not discovered |
| Laundry Room Dimmer | KS230 | `192.168.99.6` | `light.laundry_room_laundry_room_dimmer` | Manual add by host if not discovered |
| Above Coffee Bar (Recessed) | HS200 | `192.168.99.98` | `switch.living_room_above_coffee_bar_recessed` | Manual local integration |
| Coffee Bar Cabinets | HS200 | `192.168.99.201` | `switch.living_room_coffee_bar_cabinets` | Manual local integration |
| Entryway Cutout | HS200 | `192.168.99.15` | `switch.hallway_first_floor_entryway_cutout` | Manual local integration |
| Island Lights | HS200 | `192.168.99.133` | `switch.kitchen_island_lights` | Manual local integration |
| Kitchen Flood Lights (Recessed) | HS200 | `192.168.99.157` | `switch.kitchen_kitchen_flood_lights_recessed` | Manual local integration |
| Living Room Fan | HS200 | `192.168.99.37` | `switch.living_room_living_room_fan` | Manual local integration; fan represented as on/off switch |
| Living Room Flood Lights | HS200 | `192.168.99.53` | `switch.living_room_living_room_flood_lights` | Manual local integration |
| Master Fan | HS200 | `192.168.99.171` | `switch.master_bedroom_master_fan` | Manual local integration; fan represented as on/off switch |
| Upper Cabinet Lighting | HS200 | `192.168.99.104` | `switch.kitchen_upper_cabinet_lighting` | Manual local integration |
| Upstairs Loft Fan | HS200 | `192.168.99.181` | `switch.loft_upstairs_loft_fan` | Manual local integration |
| Half-Bathroom | KS200M | `192.168.99.153` | Unconfirmed; generic SmartThings entity `switch.tp_link_smart_switch_3e00` is a suffix match | **Hold** for physical confirmation |
| Master Closet | KS200M | `192.168.99.105` | Unconfirmed; generic SmartThings entity `switch.tp_link_smart_switch_36e9` is a suffix match | **Hold** for physical confirmation |
| Master Bathroom Motion | KS200M | `192.168.99.134` | Unconfirmed; generic SmartThings entity `switch.tp_link_smart_switch_c3b4` is a suffix match | **Hold** for physical confirmation |

**Important:** The SmartThings mappings in this list are *candidate label matches*, not cryptographically verified MAC-to-cloud identifiers; verify with native TP-Link model/MAC and physical operation before switching source.

## Dashboard deployment

- A new five-view built-in Home Assistant YAML dashboard is staged as `deploy/home-assistant/project-iot-dashboard.yaml`: Quick, Downstairs, Upstairs, Media, Project IoT diagnostics.
- It currently uses **Office native local**; other household tiles are backed by already-present SmartThings entities, preserving their operation while migration proceeds.
- It does **not** change HomeKit exports, does not require custom JavaScript or a new web app, and does not replace the existing Home Assistant Overview dashboard.
- Registered as `lovelace.dashboards.project-iot` in `configuration.yaml`, deployed to `/config/project-iot-dashboard.yaml`.
- Needs **Home Assistant restart with local sudo** to register the new sidebar dashboard, then inspect the UI at `http://192.168.99.129:8123/project-iot/quick` before redirecting the Pi's current one-shot Chromium kiosk.
- Avoid any static user token or password in the kiosk URL. Preserve browser exit to desktop to recover Wi-Fi manually.

## Next migration batches

**Batch 1:** Three actively auto-discovered dimmers (Master Bedroom HS220, Upstairs Hallway KS230, Stairs KS230). These require the Home Assistant integration UI/auth; no physical switching by script. Validate full MAC and light brightness.

**Batch 2:** Other non-motion HS200 and KS230, one or a few per session. Manual host onboarding as necessary. Prefer native entity IDs in dashboard after verification. Keep SmartThings until each migrated entity has been tested.

**Batch 3:** KS200M motion-aware switches, after confirming automation implications and correct identity. Avoid bulk switch toggles or importing other physical devices by ambiguous display name.

**Batch 4:** Explicit Apple Home exposure approvals per verified local entity, one room at a time. Changing HomeKit `entity_id` may cause accessory room/scene assignments to reset; never reset or re-pair entire bridge casually.

## Status / risk summary

- Office native Siri path: **accepted**.
- Entire-home dashboard: **deployed to config, activation pending container restart**.
- Other 18 native TP-Link migrations: **not yet performed**.
- Home Assistant standard Overview: preserved.
- Project IoT systemd discovery, MCP and special control approval policy: preserved.
- Raspberry Pi Wi-Fi reliability problem: known and intentionally deferred by owner.
