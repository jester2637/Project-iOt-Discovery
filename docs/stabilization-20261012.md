# Stabilization checkpoint - October 12, 2026

Base: 499c11a50ec340af687108fc2f09c2c8fcee9710.
Branch: fix/stabilization-20261012.

## Changes
- Ambiguous strong/IP identity observations are rejected without creating or mutating a device.
- Batch ingestion continues past ambiguous observations; scan results/events and stats expose rejection counts.
- Ingestion updates indexes incrementally, including removal of obsolete rotating BLE addresses.
- SQLite ingestion and observation counts run off the event-loop thread. Ingestion holds its registry lock until the write completes, including normal task cancellation.
- Touchscreen controls remain disabled while sending and reconciling. Repeated taps cannot change the display or issue another pending command.
- Failed commands refresh inventory and report uncertainty. Older inventory responses cannot overwrite newer state.
- The quick-control API includes field freshness/source/timestamp metadata; the touchscreen labels stale power values.
- Clicking a media-volume range no longer sends a null-valued transport command.

## Validation
- Initial focused Python tests: 24 passed.
- Broad suite with automatic discovery disabled for isolation: 757 passed; one health test expected discovery enabled.
- That health test passed separately with its expected automatic-discovery setting.
- Final stabilization and quick-control tests, including freshness: 25 passed.
- Five JavaScript behavior scenarios passed against an exact copy of the changed touch.js (SHA256 4f50378ebfa17636f6820a12d592316b5ee98d375e4b3a32c99c0b8930a1e732).
- Run JavaScript checks on a machine with Node: node tests/test_touch_behavior.cjs
- git diff --check passed.
- No physical device writes were performed.

## Preserved work
The existing Pi history, including the nine previously unpushed appliance commits, is preserved in:
 /home/iotuser/iot-backups/pre-stabilization-20261012.bundle
Git verified the bundle as a complete history.

## Activation and rollback
The Python service must be restarted after the production checkout is advanced.
This connection cannot restart it because sudo requires a password.
After activation, reload Chromium to pick up the changed script.

Rollback code reference: 499c11a50ec340af687108fc2f09c2c8fcee9710.
No database schema migration or duplicate deletion is included.

## Remaining work
Existing duplicate records are deliberately preserved. Ambiguous observations will be counted and skipped until identity conflicts are resolved; skipping is containment, not identity recovery.
Database cleanup requires a verified consistent backup and reviewed mappings that preserve canonical IDs, allowlists, overrides, and audit relationships.
Kasa authentication failures, bounded command deadlines, phone-dashboard parity, and persistent trusted-panel enrollment remain open.
Hardware acceptance and a discovery soak are still required after restart.
