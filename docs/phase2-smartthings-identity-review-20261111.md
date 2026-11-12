# Phase 2 — SmartThings cloud-to-local identity review

**Created:** 2026-11-11 (America/New_York)  
**Status:** Read-only, evidence-gated review adapter; no promoted cloud-to-local identities.  
**Branch:** `feature/phase2-ha-identity-crosswalk-20261111` (draft PR #102).  
**Script:** `scripts/phase2_smartthings_review.py`.

## Motivation

The current Project IoT registry identifies 19 locally authenticated Kasa
devices by MAC, model, and Kasa alias. Home Assistant has both native
`tplink` device records and *separate* SmartThings cloud device records.
The SmartThings records have cloud UUIDs but **no MAC connections**. Project
IoT does not presently store SmartThings UUIDs or an authenticated mapping
between SmartThings device UUIDs and the physical devices' MACs.

It would be a serious mistake to merge a cloud record into a physical
record solely because their editable labels or manufacturer/model match.
This adapter reports **review candidates**, never approved associations.

## Live baseline — 2026-11-11 evening

| Measurement | Count |
|---|---:|
| HA SmartThings cloud device records (with SmartThings entities) | 26 |
| HA SmartThings entities | 37 |
| Unique, correctly formatted HA SmartThings vendor UUIDs | 26 |
| Local Project IoT authenticated Kasa devices | 19 |
| Unique identical authenticated alias + matching model review candidates | 15 |
| Ambiguous cloud/local name-model candidates | 0 |
| Unresolved cloud records without such review candidates | 11 |
| **Confirmed SmartThings UUID → local Kasa MAC associations** | **0** |

The 11 unresolved include the four TP-Link SmartThings records for which
exact alias+model did not find a candidate, plus seven records from other
manufacturers or missing manufacturer data. Those should not be treated
as discovery failures; some represent cloud-linked televisions and
thermostats requiring source-specific identity evidence.

These results are distinct from the original Phase 2 exact MAC crosswalk,
which confirmed all **19 native TP-Link HA device records** against the
Project IoT registry. A confirmed native MAC match does **not** automatically
establish that an independent SmartThings UUID belongs to the same device.

## Allowed evidence and fail-closed rules

- Require a SmartThings HA device with an actual
  `core.device_registry.identifiers = [["smartthings", "<UUID>"]]`
  entry and at least one SmartThings-platform HA entity.
- Require a *unique*, canonical SmartThings UUID. Duplicated/malformed
  vendor IDs are invalid and **never** become review candidates.
- For review **only**, compare TP-Link cloud device name/name_by_user
  with Project IoT's `metadata.kasa.authenticated_alias` from an
  authenticated local Kasa read, and compare model after removing
  a simple market suffix like `(US)`.
- Require a real, non-zero unicast local device MAC for a local candidate.
- If several cloud devices claim one local candidate, or several local
  devices share the same alias/model, flag the review as ambiguous.
- **Never** automatically promote alias/model suggestions into confirmed
  identities, editable metadata, discovery merges, control permissions,
  HomeKit configuration, scenes, or automation.

Cloud UUIDs, MACs, room and device names are sensitive household inventory.
Do not put the full report in Git, issues, public logs or a browser.

## Review workflow

1. Confirm a proposed cloud-to-local pair by **independent physical
   observation** of the exact SmartThings accessory and the corresponding
   Kasa device, or by a trusted vendor/API response explicitly containing
   both the SmartThings UUID and verified physical MAC/device identifier.
2. Record the source, evidence reference, observed physical MAC, HA
   SmartThings vendor UUID, Project IoT device ID, date and approver in a
   **private approval artifact**. Do not silently generate these approvals.
3. Implement a separate approval-ledger validator after determining its
   provenance and access-control requirements. Even owner-confirmed
   links are not automatic permission to actuate a device.
4. Only *then* allow a read-only joined inventory view to display a
   confirmed SmartThings-to-local relationship. Reserve actuation for the
   existing independently gated control policy.

Current script deliberately stops before step 2; its output is an
**untrusted review queue**, not an authoritative identity ledger.

## Running on the Pi

No sudo, HA API token, credentials, service restart, or device write needed.
Keep the source in the detached Phase 2 worktree:

```sh
cd /home/iotuser/project-iot-phase2
git fetch origin feature/phase2-ha-identity-crosswalk-20261111
git checkout --detach FETCH_HEAD

/home/iotuser/project-iot-discovery/.venv/bin/python \
  /home/iotuser/project-iot-phase2/scripts/phase2_smartthings_review.py \
  --project-db /home/iotuser/project-iot-discovery/data/iot_discovery.db \
  --ha-storage /home/iotuser/project-iot-homekit/deploy/home-assistant/config/.storage
```

The default output contains only aggregate metrics. For a **private**
review queue containing cloud IDs, aliases and candidate Project IoT
devices, provide an explicit fresh destination **outside every Git
checkout**; the file is created exclusively with mode `0600`:

```sh
/home/iotuser/project-iot-discovery/.venv/bin/python \
  /home/iotuser/project-iot-phase2/scripts/phase2_smartthings_review.py \
  --project-db /home/iotuser/project-iot-discovery/data/iot_discovery.db \
  --ha-storage /home/iotuser/project-iot-homekit/deploy/home-assistant/config/.storage \
  --private-output /home/iotuser/iot-backups/phase2-smartthings-review-20261111.json
```

The command **refuses an existing filename** and never rewrites either
source registry. The report should stay private and local until an
explicit off-device inventory backup policy is approved.

## Acceptance tests

- [x] Live data schema inspection, using only aggregate output.
- [x] Stable SmartThings UUIDs found for all 26 cloud device records.
- [x] 15 candidate pairs identified strictly as review-only.
- [x] Name/IP-only claims are never promoted into identity.
- [x] Duplicate SmartThings UUID and one-to-many name conflicts fail closed.
- [x] Wrong manufacturer and model refuse suggestions.
- [x] Tests verify redacted stdout, opt-in 0600 private output,
      and no overwrite.
- [ ] Produce and privately review physical/vendor evidence for each
      SmartThings-to-local association the owner wants linked.
- [ ] Build the authenticated, minimally scoped read-only joined inventory
      API and UI after reviewing permissions and output privacy.
- [ ] Accept the resulting interface in the 7-inch Pi touch UI.

**Operational invariant:** Existing native Kasa, Siri, HomeKit and
Home Assistant controls are unchanged. Phase 1's 24-hour soak
automation remains independent and unaffected.
