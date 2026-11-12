# Phase 2 — Home Assistant ↔ Project IoT identity crosswalk

**Established:** 2026-11-11 (America/New_York)  
**Status:** Read-only prototype deployed in an isolated Pi Git worktree. No production service or HA registry modification.  
**Branch:** `feature/phase2-ha-identity-crosswalk-20261111` (based on production core commit `cb72c97`).

## Objective and scope

Provide one auditable view of how Home Assistant's device/entity registry relates
to Project IoT's discovered device records. This is **not** a second home-control
engine and does not connect Home Assistant entities to physical control permissions.

The Phase 2 CLI `scripts/phase2_ha_crosswalk.py` reads exactly:

1. `data/iot_discovery.db`: `devices.record_json` under SQLite `mode=ro` and
   `PRAGMA query_only`. It does not instantiate `SQLiteStore`, which
   otherwise initializes schemas and WAL configuration.
2. Home Assistant `.storage/core.device_registry`: device IDs, MAC
   connections and optional `via_device_id` relationships.
3. Home Assistant `.storage/core.entity_registry`: association of HA entity
   IDs/platforms with HA device IDs, including disabled entity flags.

**It does not read HA `core.config_entries`** (which may include credentials),
HA pairing secrets, automation configurations or HA's internal state recorder.
It never POSTs, publishes control calls, modifies source files, changes HomeKit,
or changes Wi-Fi.

## Explicit matching policy

A physical identity match is **confirmed** only when:

- A syntactically valid, unicast 48-bit MAC appears in a **current** Project
  IoT device record and HA's `connections: [["mac", "..."]]` field.
- HA's MAC connections point to exactly **one Project IoT device**.
- That Project IoT device is claimed by exactly **one HA device**.

Any conflict or one-to-many overlap is labeled **ambiguous** (fail closed).
Names, IP addresses, manufacturer, model, Bluetooth identifiers, HA
`unique_id`, and `identifiers` are deliberately **not** identity evidence
at this stage. DHCP reuse and cloud/bridge virtual devices make loose matching
unacceptable.

HA `via_device_id` links can be included as **advisory parent-child
relationships only**. A child of a matched parent does *not* become a physical
match itself. HA entity counts are distinct from physical-device counts, and
a HA device can have zero enabled entities.

## First live baseline — 2026-11-11 at approximately 19:37 ET

| Measurement | Result |
|---|---:|
| Project IoT discovered devices | 112 |
| Project IoT records with usable MAC | 78 |
| Home Assistant registered devices | 57 |
| Home Assistant entities | 181 |
| HA devices with usable MAC | 23 |
| **One-to-one exact-MAC matches** | **21** |
| Confirmed native TP-Link/Kasa device records | **19** |
| Confirmed webOS TV device records with enabled entities | 1 |
| Additional confirmed hub record with no enabled HA entity | 1 |
| Ambiguous HA identity records | **0** |
| HA devices with MAC but no Project IoT match | **2** |
| HA devices with no usable MAC | **34** |
| Project IoT devices not confirmed in HA by this policy | 91 |
| Project IoT MAC collisions | 0 |

A private exception review identified the two unmatched MAC-bearing HA
devices as a **Home Assistant HomeBridge** and an **Apple HomePod**. Those are
not unexplained Kasa integration failures. One matched `V3_HUB` record
has no enabled HA entity; identity success does not imply physical control.

Of 34 HA device records without usable MAC connections, **26 are
associated with SmartThings entities**, 3 with Cast, and the rest with
platforms such as Sun, Backup, Met.no, Google Translate or no entities.
19 of those MAC-less records report manufacturer TP-LINK, 2 Resideo,
2 Samsung Electronics, 2 LGE, with the remainder other categories.
These are likely a mixture of cloud/secondary representations, but
**no same-device conclusion is permitted without additional verified
evidence**. Two no-MAC records use HA
`via_device_id` relationships to a MAC-confirmed parent; those relationships
remain advisory only.

The match includes 60 enabled `tplink` entities spread across 19 confirmed
physical Kasa HA device records. Multiple entities per device are expected.

## Local usage

No HA API token and no sudo are required; run as `iotuser`. The source
repository's production branch must remain untouched. On the Pi:

```sh
# Optional, already installed in a detached worktree:
git -C /home/iotuser/project-iot-phase2 fetch origin feature/phase2-ha-identity-crosswalk-20261111
git -C /home/iotuser/project-iot-phase2 checkout --detach FETCH_HEAD

# Read-only aggregate results printed to terminal (no MACs/device names/IDs):
/home/iotuser/project-iot-discovery/.venv/bin/python \
  /home/iotuser/project-iot-phase2/scripts/phase2_ha_crosswalk.py \
  --project-db /home/iotuser/project-iot-discovery/data/iot_discovery.db \
  --ha-storage /home/iotuser/project-iot-homekit/deploy/home-assistant/config/.storage
```

To save *detailed*, potentially sensitive mappings for local troubleshooting,
explicitly select a new path outside the Git checkout:

```sh
/home/iotuser/project-iot-discovery/.venv/bin/python \
  /home/iotuser/project-iot-phase2/scripts/phase2_ha_crosswalk.py \
  --project-db /home/iotuser/project-iot-discovery/data/iot_discovery.db \
  --ha-storage /home/iotuser/project-iot-homekit/deploy/home-assistant/config/.storage \
  --private-output /home/iotuser/iot-backups/phase2-crosswalk-another-date.json
```

The CLI refuses an existing output path, writes with private `0600`
permissions and outputs only **aggregate** metrics to stdout. Never upload
the detailed report into GitHub or a public issue; it contains household
device names, stable identifiers and MACs. The initial private report is
located on the Pi at
`/home/iotuser/iot-backups/phase2-identity-crosswalk-20261111-final.json`
(approx. 52 KiB, `0600`; contains confirmed matches, MAC-less
SmartThings categorization, and advisory parent-child links).

## Next development gates

- [x] Distinct Phase 2 Git branch; production core and HA unchanged.
- [x] Exactly matched all 19 Kasa primary HA device records.
- [x] Ambiguous same-MAC tests fail closed.
- [x] Private on-Pi detailed report and redacted aggregate stdout.
- [ ] Evaluate the 34 MAC-less records using **source-specific**, verified
      identifiers and HA relationships, without promoting name/IP guesses.
- [ ] Define a narrow, read-only API contract for the unified inventory
      dashboard with authorization and output privacy checks.
- [ ] Render a **read-only** unified device details view in Home Assistant or
      Project IoT; no token-bearing registry files ever served to browsers.
- [ ] Establish a refresh strategy that avoids duplicate storage, writes or
      high-frequency polling of Home Assistant registries.
- [ ] Obtain user acceptance of the view, then treat this crosswalk as the
      default device reference for later integrations.

## Phase 1 preserved in parallel

The Phase 1 core is active, with 24/24 Kasa live-state fields fresh and a
verified SQLite recovery snapshot; the one-time 24-hour soak check for the
2026-11-11 18:04:09 ET service restart remains scheduled. This Phase 2 work
**does not** change the Phase 1 automation, service state or backup. An
off-device backup destination has not yet been selected; **do not silently
upload household registry data to a cloud account**.
