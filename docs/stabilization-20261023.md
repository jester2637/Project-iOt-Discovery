# Stabilization checkpoint - October 23, 2026

Head: `6dc3835 Bound service shutdown cleanup`.
Branch: `feature/vendor-cloud-provider-framework-v36`.
Remote state at checkpoint: local branch and matching origin branch are synchronized (`0 behind / 0 ahead`).

## Identity and retention stabilization

- Historical mDNS duplicate growth is contained and cleaned without changing strong device identity.
- Exact mDNS service-tuple continuity may recover a weak ambiguous sighting only when stronger MAC/service-ID/IP evidence cannot resolve it and exactly one strong anchor exists.
- Multiple strong mDNS tuple anchors still fail closed; names alone never merge devices.
- Six reviewed residual LG mDNS-only records were reconciled offline into their two strong LG TV anchors.
- Modified-EUI-64 IPv6 addresses are removed from current state only when they decode to a MAC uniquely owned by another device. Privacy IPv6 addresses and unknown alternate interfaces remain untouched.
- The Pi workstation mDNS advertisement now promotes a syntactically valid, nonzero bracketed MAC while ignoring the all-zero placeholder.
- `GET /device-identity-integrity` and MCP `device_identity_integrity` report weak mDNS-only records, duplicate exact mDNS tuples, and foreign EUI-64 ownership without mutating registry state.
- Final production identity state: 94 devices, 0 identity errors, 0 identity warnings, no weak mDNS-only records.
- Raw observation retention remains seven days with 365-day daily summaries and bounded catch-up. The long maintenance window temporarily created an expected retention backlog; catch-up remained enabled and error-free.
- Final retention acceptance after restart: 0 expired observations, 0 estimated cleanup runs, no storage warnings, and no cleanup error.

## Vendor-cloud provider checkpoint

- Blink remains the only registered vendor-cloud provider and remains `experimental_blocked`.
- `blinkpy` 0.25.9 is present.
- REST observability is available at `/vendor-cloud/providers` and `/vendor-cloud/inventory`.
- Read-only MCP observability is available through `vendor_cloud_providers` and `vendor_cloud_inventory`.
- Global `registry_integrity` now fails closed if a vendor-cloud provider unexpectedly exposes execution, control, or raw media.
- Two previously user-confirmed Blink mappings were upgraded offline from legacy `camera.video` overrides to also include `camera.provider.blink`.
- The migration required the exact legacy `User-confirmed Blink mapping:` note, preserved all existing override fields/capabilities, rejected stale plans, and never inferred Blink from Amazon vendor/OUI evidence alone.
- Final live inventory contains exactly two Blink candidates:
  - `593a53b7-ac29-425e-99f5-005a6c496ab2` - Front door video doorbell.
  - `f244e0c0-f458-4ad6-9463-7355f98c631a` - G8V1-GH02-2447-569U network camera.
- Vendor-cloud authentication, provider account inventory, live-view execution, raw-media exposure, device mutation, and physical control remain disabled.

## Shutdown reliability

- A maintenance stop exposed a real systemd shutdown defect: the service exhausted `TimeoutStopSec=15` and was SIGKILLed, leaving `Result=timeout`.
- MCP lifespan shutdown was isolated and proved clean in 205 ms with background loops disabled.
- Retention was measured directly and was not the blocker: backlog query ~1 ms; one normal bounded prune ~0.48 seconds.
- Kasa protocol cleanup previously awaited `protocol.close()` without a deadline. All Kasa close paths now use a bounded cleanup helper.
- Service background tasks now have named tasks, a bounded first shutdown window, a second cancellation, and diagnostics for delayed/incomplete shutdown.
- Regression coverage includes a Kasa protocol whose `close()` never returns and a stubborn background task requiring a second cancellation.
- Production acceptance after the fix:
  - clean stop: `ActiveState=inactive`, `SubState=dead`, `Result=success`;
  - `MainPID=0`, port 8080 closed, SQLite database released;
  - normal SIGTERM exit (`ExecMainStatus=15`), no SIGKILL;
  - approximately 10 seconds from active-exit to inactive-enter, inside the 15-second systemd stop budget.

## Validation

- Final Python suite: 832 passed.
- `git diff --check` passed before commits.
- Live `health` reports status OK, Hailo present, SQLite persistence, automatic discovery enabled, live-state refresh enabled, and control policy enabled only under the existing gates.
- Live `registry_integrity`: OK with no issues.
- Live `device_identity_integrity`: OK with 0 errors and 0 warnings.
- Live vendor-cloud inventory: exactly 2 Blink candidates; authentication/live-view/raw-media/control/device-mutation flags remain false.
- Live Office HS200 read-only state succeeds and is fresh.
- SQLite `PRAGMA quick_check`: OK; foreign-key check: 0 errors.
- MCP surface contains 66 tools, including `registry_integrity`, `device_identity_integrity`, `vendor_cloud_providers`, and `vendor_cloud_inventory`.
- No physical device write was performed during this stabilization work.

## Control-scope invariant

Physical smart-home write authority remains restricted to the existing Office Kasa HS200 only. This checkpoint does not add a new control adapter, device, operation, vendor-cloud write path, or broader allowlist.

## Rollback and preserved evidence

- `/home/iotuser/iot-backups/pre-duplicate-cleanup-20261023.sqlite3`
  - SHA-256 `132eb76a412a3b12445fd5ac6d7e08c1d841ee6614340b9bb5048fa457fd5104`.
- `/home/iotuser/iot-backups/pre-mdns-orphan-reconcile-20261023.sqlite3`
  - SHA-256 `12ed0cc1db73b223429049248703e6523c493b4fe1dac665bae9cdcb18aefa3c`.
- `/home/iotuser/iot-backups/pre-identity-selfheal-20261023.json` contains the targeted pre-self-heal LG/Pi records.
- `/home/iotuser/iot-backups/pre-blink-provider-marker-20261023.json`
  - SHA-256 `054f69c96cb22a4c4ce90c9d2c6019264e04b4c334df8784c292d0e8f9f898e0`.
- The earlier `/home/iotuser/iot-backups/verified-snapshot-20261012.sqlite3` remains preserved.

## Production state

- Service is enabled and active.
- Current production process started at 2026-10-23 17:37:09 EDT with PID 471041 and zero service restarts at verification.
- Registry remains 94 devices.
- Control audit remains 40 rows.
- Feature branch is pushed and synchronized with origin through `6dc3835` before this checkpoint document commit.
- Existing unrelated untracked artifacts `gstshark_2026-10-03_21:23:52/` and `hailort.log` remain untouched.

## Next development boundary

Identity stabilization, historical duplicate cleanup, Blink candidate observability, and graceful service shutdown are accepted. Continue vendor-cloud/provider work only through explicit read-only capability or separately reviewed authorization work. Do not widen physical control authority as a side effect of provider development.
