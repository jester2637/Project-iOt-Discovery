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

## Follow-up: verified snapshot and cleanup planning

The running service remained at 11,396 devices for approximately eight hours,
while rejecting 1,121 ambiguous sightings and continuing normal discovery.

A read-only pinned SQLite transaction produced a complete 2,856,656,896-byte
snapshot at /home/iotuser/iot-backups/verified-snapshot-20261012.sqlite3.
The copy passed PRAGMA quick_check and contained 11,396 devices. The previous
.incomplete backup remains unusable.

scripts/plan_duplicate_cleanup.py is a read-only planner with no apply mode.
It compares mDNS-only records after removing only ID and creation/last-seen
timestamps, excluding records with MAC, BLE, or service IDs. It checks all text
fields in other tables for references, including embedded JSON. Observations
and identity keys are counted for preservation, not proposed for deletion.
Multiple protected IDs block a group; one protected ID becomes its canonical ID.

The snapshot plan found five exact-payload groups of 4,410, 2,695, 2,050,
2,049, and 101 records: 11,300 possible redirects, with no protected references
found in the scanned database tables. External client/configuration references
are not covered. Plan saved privately on the Pi:
 /home/iotuser/iot-backups/duplicate-cleanup-plan-20261012.json

No production records were changed. Before an actual migration: stop the
service through authorized administration, take a fresh verified backup,
revalidate mappings and external references, and use a transactional migration
that preserves observation history, identity keys, and timestamp bounds.
The planner does not establish physical-device identity beyond exact stored
payload equivalence. Three focused planner tests passed on the Pi.

## Continued stabilization checkpoint

Additional fixes on the stabilization branch:
- Close Kasa protocols when authenticated updates are cancelled.
- Close every discovered Kasa protocol when parsing any discovery record fails.
- Record sanitized Kasa failure stages (discovery, initial_state, write,
  state_confirmation), including quick-control audit details. Never replay writes.
- Reject quick-control success when the executor returns false or omits executed.
- Phone controls now avoid speculative power/media state, disable controls during
  commands and reconciliation, discard older refresh responses, and label stale data.
- Health tests exercise both discovery settings without starting scan workers.
- Prepare a GitHub Actions template for Python 3.13 tests and both Node 24 UI
  behavior suites at docs/ci-tests-workflow.yml. GitHub rejected activation because
  the connected OAuth app lacks workflow scope. Original commit is preserved on
  local checkpoint/ci-workflow-20261012; no active workflow was published.

Validation: 772 Python tests passed with auto-discovery and physical-write gates
disabled in the test environment. Five touchscreen and four phone behavior
scenarios passed using Node 24.19.0; phone source/test hashes matched the Pi copies.
A live health read succeeded in 0.8 seconds; an Office read-only state request
succeeded in 1.41 seconds. This single read does not establish Kasa reliability.

Deployment: the running production process still uses commit 02068b4.
New backend fixes require an authorized systemd restart after fast-forwarding the
production checkout. No physical-device commands or duplicate deletions were run.

Next: authorize/install CI, activate the tested build during an authorized restart,
then gather failure-stage evidence if intermittent Kasa errors recur. Duplicate
migration still needs a reviewed identity mapping and an offline maintenance
window. Keep unsupported integrations and roadmap features separate from verified
working capability; do not expand provider write authority as part of stabilization.

## Post-restart Kasa diagnosis and transport fix

Confirmed production restart at 2026-10-12 20:54:09 EDT (PID 360009), source
f19bc9a; health returned OK in 0.37 seconds, device count remained 11,396,
and served phone JavaScript matched the checked-out file.

Three Office state reads produced failure/success/failure. Both failures were
authentication failures at initial_state. Five subsequent unauthenticated
discovery probes showed the same target alternating XOR and IOT.KLAP with
login_version=2. Installed python-kasa 0.10.2 get_protocol selects KlapTransport
(v1) for all IOT.KLAP advertisements, ignoring that login version.

The runtime now replaces this transport with the existing KlapTransportV2
builder only after fresh discovery passes the MAC identity check and explicitly
advertises IOT.KLAP v2. Cached registry metadata does not select the transport.
The superseded discovery protocol is closed before the replacement is built.
No retries or physical writes were added.

Validation: 34 focused Kasa tests passed, including fresh-v2 selection,
identity mismatch rejection, credential gates, and cancellation cleanup.
Six consecutive read-only Office requests from the patched worktree succeeded
in 0.20-0.66 seconds, including one using corrected KLAP-v2. This establishes
a successful live v2 read, not long-term reliability or physical-write acceptance.
The running service needs another authorized restart to load this new fix.

## October 13 follow-up

Confirmed user restart loaded a7bf4a1 at October 12 20:57:09 EDT, PID 360158.
Immediate post-restart verification passed six Office reads plus one read each
for HS200, HS220, KS200M and KS230; both sampled dimmers returned brightness.

At approximately October 13 01:39 EDT, the same service process remained active.
Health returned OK in 1.05 seconds. Device count remained 11,396, with 434
ambiguous observations rejected since restart and 2,711,821 observations stored.
A fresh read-only sample of all four models passed (1.54-3.52 seconds). These
samples support the transport fix but do not establish uninterrupted fleet
reliability or validate physical writes.

The duplicate plan needed an additional warning: all five exact-payload groups
share IP evidence with records outside their groups, including multi-source
records. IP overlap does not prove physical identity, and deleting exact
duplicates alone may leave ambiguity unresolved. The planner now reports this
condition and the outside-group overlap count. Four planner tests pass,
including a multi-source record sharing an IP without being proposed for merge.
Updated read-only plan:
 /home/iotuser/iot-backups/duplicate-cleanup-plan-20261013.json

No production database merges/deletions or physical-device commands were run.
Remaining blockers: review duplicate identity mappings and external references,
schedule authorized offline database maintenance, and grant/install GitHub CI
workflow permissions. Runtime transport fixes are active; no additional restart
is required for this planner/documentation-only follow-up.
