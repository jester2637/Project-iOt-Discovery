# Project IoT — Kasa to Home Assistant migration matrix
**Live inventory snapshot:** November 7, 2026.  
**Sources:** Project IoT authenticated Kasa inventory/REST control-inventory; Home Assistant native entity/device/config registries; user's previous Office control test.  
**Status updated 2026-11-07 ~17:10 ET:** **18 of 19** Project IoT Kasa devices are now registered in Home Assistant via the native TP-Link integration, each matched against the Project IoT inventory using the **full MAC address**. One remains missing from the native integration: Upstairs Hallway Lights (KS230, `192.168.99.126`). The Pi can ping that device; its SmartThings entity remains available. All 18 local primary entities have readable on/off states; this is **not proof that physical toggling or dimming has been exercised**. The user physically verified the Office path only.

**Dashboard update:** The Home Assistant `Project IoT` dashboard now has **six** views, including **Local Kasa Test** (`/project-iot/local-kasa`). That view exposes the 15 native **non-motion** control entities for one-by-one testing; it does not change the established Quick/room controls, HomeKit export, or the Pi's boot-time kiosk.

## Routing policy

- HA's existing **SmartThings** entities remain available for immediate room dashboard controls. Existing cloud connectivity is retained until individually replaced.
- The first user-validated **native local TP-Link** HA integration is **Office HS200**, IP `192.168.99.107`, MAC `48:22:54:2e:65:95`, entity `switch.office_office`. Physical toggle and HomeKit/Siri operation user-confirmed.
- HomeKit YAML is a strict include-only allowlist of **Office** and the harmless virtual test helper. Do **not** broadly export all SmartThings devices merely because they exist in Home Assistant.
- Native TP-Link device onboarding is through Home Assistant's integration UI/config flow and often requires account authentication. Do not inject credentials into source code, write HA's `.storage` registry directly, or assume adding one device imports all others.
- Each new device: verify manufacturer/model/IP/**full MAC**; confirm real on/off or dimming operation; identify precise HA entity ID; de-duplicate old SmartThings dashboard entity before replacing; then request allowlist approval for Siri/Apple Home.
- For KS200M motion switches, avoid disabling motion behavior or automations during migration. Their HA SmartThings IDs are ambiguous until physically verified.

## Current 19 Kasa targets

| Area / name in Project IoT | Model | LAN IP | Currently known Home Assistant SmartThings entity | Native TP-Link / next action |
|---|---|---|---|---|
| Office | HS200 | `192.168.99.107` | `switch.office_conners_room` | **Accepted:** `switch.office_office` (native, in HomeKit) |
| Master Bedroom Spotlight Dimmer | HS220 | `192.168.99.58` | `light.master_bedroom_master_bedroom_dimmer` (name differs) | `light.master_bedroom_master_bedroom_spotlight_dimmer` — native registered, physical dimming test pending |
| Upstairs Hallway Lights | KS230 | `192.168.99.126` | `light.hallway_upstairs_hallway_lights` | **Missing native setup**. SmartThings `light.hallway_upstairs_hallway_lights` still in use; ping succeeds. |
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
- Main Quick and room views currently use **Office native local** with other preexisting SmartThings entities. A separate **Local Kasa Test** view contains the 15 MAC-matched non-motion TP-Link local controls for user testing; KS200M motion switches are intentionally excluded from test controls.
- It does **not** change HomeKit exports, does not require custom JavaScript or a new web app, and does not replace the existing Home Assistant Overview dashboard.
- Registered as `lovelace.dashboards.project-iot` in `configuration.yaml`, deployed to `/config/project-iot-dashboard.yaml`.
- Home Assistant was restarted by the owner to activate the original dashboard. Subsequent YAML dashboard view changes were deployed without restarting the running container. User confirmed dashboard access; Pi's original Chromium kiosk remains untouched.
- Avoid any static user token or password in the kiosk URL. Preserve browser exit to desktop to recover Wi-Fi manually.

## Next migration batches

**Batch 1:** Master Bedroom HS220 and Stairs KS230 have native entities with full-MAC identity matching; user physical switching and brightness testing remains. Upstairs Hallway KS230 is still absent from native HA despite being online on LAN; repeat integration UI onboarding for `192.168.99.126`.

**Batch 2:** The other non-motion HS200 and KS230 devices are registered natively and visible in the Local Kasa Test view. Perform one-by-one physical tests before switching the established room dashboards. Keep SmartThings until each migrated entity has been tested.

**Batch 3:** The three KS200M motion-aware switches are now registered natively with full MAC match, but are excluded from the testing view pending verification of automation implications. Avoid bulk switch toggles or importing other physical devices by ambiguous display name.

**Batch 4:** Explicit Apple Home exposure approvals per verified local entity, one room at a time. Changing HomeKit `entity_id` may cause accessory room/scene assignments to reset; never reset or re-pair entire bridge casually.

## Status / risk summary

- Office native Siri path: **accepted**.
- Entire-home dashboard: **active, user accessed it; six views**.
- **18/19** Kasa native integrations connected; 15 non-motion controls in test view, including accepted Office. One missing: Upstairs Hallway; remaining native controls not physically tested.
- Home Assistant standard Overview: preserved.
- Project IoT systemd discovery, MCP and special control approval policy: preserved.
- Raspberry Pi Wi-Fi reliability problem: known and intentionally deferred by owner.
