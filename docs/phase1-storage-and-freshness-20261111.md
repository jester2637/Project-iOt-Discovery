# Phase 1 — Project IoT database, recovery, and state freshness
**Prepared:** November 11, 2026 (Eastern)  
**Status:** Source-side diagnostics and recovery safeguards staged; **NO live Pi changes**.  
**Working branch:** `feature/phase1-storage-observability-20261111`  
**Based on deployed Project IoT core:** `feature/vendor-cloud-provider-framework-v36`, commit `0f6a6de`.

## Why this sprint

A read-only live snapshot on November 8 showed approximately **4.1 GiB** in
`data/iot_discovery.db`, ~**75 GiB** free on the Pi root filesystem, ~**867,591**
raw observations, and **30 stale of 40** last-known state fields. This is a
historical snapshot, **not** a validated current November 11 reading.

The codebase already contains a transactional bounded observation-retention
system (7 days raw / 365 days daily summaries), a `/storage` status endpoint,
a catch-up loop, `/registry-integrity`, `/device-identity-integrity`, and
`scripts/backup_sqlite.py`. Do **not** implement a competing deletion loop.
Database size alone does not establish uncontrolled growth: SQLite can retain
reusable free pages after deletion.

## Current hard safety limits

- **No direct DELETE, VACUUM, REINDEX, checkpoint or ALTER** on the live DB.
- **No service restart**, reconfiguration of discovery cadence, changes to
  existing control policy, or hardware actuation during initial diagnostics.
- **No Wi-Fi or ISP investigation/change**; the owner explicitly deferred it.
- **No overwriting existing backups** and no copying backup files to GitHub.
- Protect SQLite backup files with mode `0600`; these contain device and
  identity evidence. A database backup alone does **not** back up Home
  Assistant pairing state, keys or local OS configuration.
- Do not run a new branch as the systemd production service without a separate
  validated rollout. Use a **separate git worktree** for diagnostics.

## Work completed in the separate branch

1. `scripts/phase1_audit.py`: opens the existing SQLite file with
   `mode=ro` and `PRAGMA query_only`; outputs aggregate row counts,
   indexed retention-cutoff backlog, SQLite allocated/reusable/used pages,
   WAL/disk bytes, raw counts by source, and fresh/stale state counts by source.
   Does **not** output device IDs or observation payloads. Expensive
   `PRAGMA quick_check` is opt-in. The retention cutoffs are CLI assumptions:
   compare with the *running* service's `/storage` endpoint.
2. `scripts/backup_sqlite.py`: corrected an invalid assumption that a valid
   backup's observation row count must never exceed current live source counts.
   Retention can delete source rows after the backup snapshot. SQLite native
   backup, `quick_check`, and foreign-key check remain the verification
   gates; backup file permissions are restricted to `0600`.
3. `scripts/phase1_backup_gate.py`: defaults to **dry-run only** and verifies
   source location, separate destination outside the repository, and at
   least two times the current DB+WAL size (or 2 GiB) in free space.
   Explicit `--execute` is required to create a verified native backup.
4. Added regression tests for read-only behavior, retention cutoff and
   freshness calculations, missing DB refusal, existing backup protection,
   safe copy permissions and simulated concurrent source shrinkage.

## Live baseline and Kasa root cause — Nov 11, 2026, 16:57 ET

CP-Server reconnected and Pi is reachable. Detached worktree
`/home/iotuser/project-iot-phase1` prepared without changing the
production source checkout.

Read-only `/storage` and Phase 1 audit agree:

- Allocated SQLite database: **4,360,933,376 bytes** (4.06 GiB).
- Reusable freelist pages: **3,358,810,112 bytes** (3.13 GiB), approximately **77%**.
- Approximately used pages: **1,002,123,264 bytes** (956 MiB).
- **915,895** raw observations in the first snapshot (source mix:
  neighbor 343,330; SSDP 237,256; mDNS 165,502; Kasa 142,808; BLE 26,999).
- **5,574,664 observations already pruned** via the built-in 7-day raw
  / 365-day daily-summary retention loop. No prior cleanup error.
- **355** expired raw observations at the instant of initial sample (a
  temporary catch-up window, below the loop's per-run budget of 20,000).
- ~75 GiB filesystem free. No file compaction, data deletion or retention
  tuning justified by this evidence.

Live-state source attribution:

| Source | Fresh | Stale |
|---|---:|---:|
| Kasa local | 0 | 24 |
| LG webOS | 4 | 0 |
| UPnP AV | 6 | 5 |
| Samsung TV | 0 | 1 |

The code in `src/iot_discovery/app.py` had an exact defect inside
`_refresh_kasa_live_state_internal`: `if not configured:` referred
to an **undefined name**, so the automatic 120-second Kasa refresh
would abort before reading devices. Changed to `if not status.configured:`
on the Phase 1 branch with synthetic configured/unconfigured tests that
cannot access hardware. The running service **has not been restarted**.

The separate 900-second Kasa metadata reconciliation path can still seed
last-known state, explaining the later temporary improvement from
**10/40 to 34/40 fresh fields** without a software deployment. Effective
Kasa credential status reports configured via `systemd_credentials`;
this is not a missing-credentials problem.

Phase 1 worktree targeted suite: **46 passed** (including Kasa regression).
Online backup preflight: **safe to attempt**, ~80.1 GB free against
~8.72 GB conservative reserve; source specified explicitly to avoid
targeting the empty detached-worktree `data/` directory.
A private native SQLite backup was started at approximately 17:00 ET;
**record completion/verification separately after it finishes**.

## Live execution sequence (after remote access returns)

The Pi and Home Assistant are production household services. Do not switch
the running branch; put this source into a separate checkout and verify it:

```sh
cd /home/iotuser/project-iot-discovery
git fetch origin feature/phase1-storage-observability-20261111
git worktree add --detach /home/iotuser/project-iot-phase1 FETCH_HEAD
cd /home/iotuser/project-iot-phase1
PYTHONPATH=src /home/iotuser/project-iot-discovery/.venv/bin/python -m pytest -q \
  tests/test_phase1_audit.py tests/test_phase1_backup_gate.py \
  tests/test_backup_sqlite.py tests/test_observation_retention.py \
  tests/test_live_state.py tests/test_live_state_persistence.py
```

With all tests passing, collect the live read-only baseline:

```sh
/home/iotuser/project-iot-discovery/.venv/bin/python \
  /home/iotuser/project-iot-phase1/scripts/phase1_audit.py \
  /home/iotuser/project-iot-discovery/data/iot_discovery.db

curl -ksS https://127.0.0.1:8080/health
curl -ksS https://127.0.0.1:8080/storage
curl -ksS https://127.0.0.1:8080/registry-integrity
curl -ksS https://127.0.0.1:8080/device-identity-integrity
```

The endpoints are local-only, read-only. Their data may include sensitive
environment context; store output only in a private local report. Compare
`/storage` effective settings to the diagnostic's assumed 7/365-day cutoffs.

Check backup capacity without writes:

```sh
/home/iotuser/project-iot-discovery/.venv/bin/python \
  /home/iotuser/project-iot-phase1/scripts/phase1_backup_gate.py \
  --source /home/iotuser/project-iot-discovery/data/iot_discovery.db
```

**Only after baseline and review**, run the already-tested backup on the Pi:

```sh
/home/iotuser/project-iot-discovery/.venv/bin/python \
  /home/iotuser/project-iot-phase1/scripts/phase1_backup_gate.py \
  --source /home/iotuser/project-iot-discovery/data/iot_discovery.db --execute
```

This is a potentially long **online** backup of the complete source snapshot.
Do not use `cp` on the live `.db` alone while WAL is active, or delete any
`-wal`/`-shm` file. The backup runner does not checkpoint/stop the service.
Verify the resulting report indicates `quick_check=ok` and
`foreign_key_errors=0`. Retain the private backup for rollback.

## Decision tree after baseline

| Measurement | Decision |
|---|---|
| `expired_raw_rows_at_assumed_cutoff > 0`, `/storage` says catch-up active | Observe bounded catch-up and errors. Do not run parallel deletion. |
| Retention error or scheduled cleanup missing | Investigate effective service config / loop, permissions and locking with no changes first. |
| Large `sqlite_reusable_bytes` | File includes reclaimable pages but may reuse them automatically. Don't VACUUM just to make the file smaller while space is ample. |
| Large `sqlite_approximately_used_bytes` with retention current | Identify source-specific ingestion rate and row/payload sizes before changing scan interval or retention policy. |
| Stale `live_state_fields` concentrated in TV / offline integrations | Distinguish expected sleep/offline behavior from failed refresh; do not blindly lower the stale threshold or increase polling rates. |
| SQLite check fails / FK check fails | Stop and preserve evidence; no cleanup. Restore only through tested recovery plan. |

## Phase 1 acceptance gates

- [ ] New branch tests pass in a separate worktree.
- [ ] Current live `/storage`, integrity, source counts, and state freshness baseline captured.
- [ ] Verified timestamped private native SQLite backup with `quick_check=ok` and no FK errors.
- [ ] Restore drill against an isolated non-production copy, with matching high-value table counts and no production writes.
- [ ] Explicit explanation of 4.1 GiB: live data, reusable pages, or backlog; no guesses.
- [ ] Source-specific diagnosis of stale state fields, with no changes to unsafe actuation.
- [ ] Two or more time-separated samples to calculate growth and record a full 24-hour service stability window.
- [ ] If code/config changes are needed, stage and test them; deploy with a documented rollback and explicit permission for elevated actions.

**Exit:** bounded data growth; retention catch-up and warnings understood;
a verified restore path; reproducible, healthy state reporting; and no
regression in Project IoT discovery, Home Assistant, Siri or the Pi kiosk.

## Verified recovery and hotfix checkpoint — November 11, 2026, 17:14 ET

- **Verified SQLite online snapshot:** `/home/iotuser/iot-backups/phase1-20261111T220626Z.sqlite3`.
  - 4,360,933,376 bytes, mode 0600, `PRAGMA quick_check=ok`,
    `PRAGMA foreign_key_check` returned zero errors.
  - Snapshot contains 112 devices, 917,058 raw observations,
    4,109 identity keys, 3,856 observation-summary rows and 40
    control audit entries.
  - Live Project IoT and Home Assistant remained available throughout.
  - A first, unverified incremental attempt was stopped and **only its own
    partial destination was removed**. The improved pinned-WAL read
    snapshot successfully completed and does not alter the source.

- **Full isolated restore drill passed:** The verified snapshot was copied
  into a new, private, nonproduction restore file via the SQLite backup API.
  Integrity check was `ok`, foreign-key error count was zero, and every
  high-value table count matched the original snapshot. The throwaway
  restored file was deleted after successful verification; the original
  snapshot remains intact.

- **Full regression:** 887 tests passed in the independent GitHub Actions
  run `43109009170`; 46 focused tests passed on the Pi before backup,
  and 5 focused tests passed in the production checkout after source staging.

- **Kasa source hotfix staged:** `feature/vendor-cloud-provider-framework-v36`
  was fast-forwarded from `0f6a6de` to `cb72c97` with the one-line
  `status.configured` fix and a non-hardware regression test.
  The active service **has not been restarted**. The user must run the
  privileged restart as a deliberate gate:

  ```sh
  sudo systemctl restart iot-discovery.service
  ```

  Afterward, verify `systemctl is-active iot-discovery.service`,
  `/health`, `/live-state/stats` after at least one ~120-second
  refresh cycle, HA and HomeKit status, and check for Kasa refresh
  exceptions before closing the bug.

- **Retention assessment:** Backlog increased from ~355 to ~1,639 rows
  between checks while no new retention pass was scheduled; the last
  successful pass was 16:53 ET and the configured normal interval is
  3,600 seconds. Thus a small temporary backlog accumulating between
  hourly passes is not, by itself, evidence of a stalled maintenance
  loop. No manual purge, VACUUM or retention change applied.

- **Remaining Phase 1 gates:** Controlled service restart by owner,
  post-restart fresh-state verification, 24-hour stability observations
  and a final non-destructive retention/size trend.


## Post-restart acceptance — November 11, 2026, 18:09 ET

Owner performed the elevated Project IoT service restart. Live checks show:

- `systemctl`: **active/running**, entered at **18:04:09 EST**;
  `Result=success`, `NRestarts=0`; source checkout is `cb72c97`.
- `/health`: **OK**, auto live-state polling enabled, interval **120 s**,
  stale threshold **300 s**.
- **Kasa local: all 24/24 state fields fresh**, with a verifiable change in
  per-provider observation timestamps between successive checks:
  - 18:07:52 sample: all Kasa fields observed around **18:06:12–18:06:16**.
  - 18:08:52 sample: all Kasa fields observed around **18:08:18–18:08:23**.
  Thus the 120-second automatic Kasa refresh is now executing, not merely
  reporting previously persisted states. This is distinct from the slower
  900-second metadata-reconciliation path.
- Whole inventory: **34/40 state fields fresh**. Remaining stale states:
  **five UPnP AV** and **one Samsung TV**; defer device-specific diagnostics
  from the Kasa fix. The Samsung value was last observed on **Oct 2** and
  must not be treated as current.
- `/registry-integrity`: **OK**, no issues;
  `/device-identity-integrity`: **OK**, 112 devices, zero errors/warnings.
- Retention: at 18:05:30 all expired raw and daily-summary backlog was
  **zero**, no recorded cleanup error, ~3.36 GB reusable SQLite pages;
  no VACUUM or manual purge required.
- Home Assistant HTTP **200**, HomeKit listener port **21063**, and
  Project IoT service active after restart. No hardware switching,
  HomeKit configuration edits or Wi-Fi changes.
- The read-only `phase1_audit.py` now reports aggregate per-provider
  oldest/newest observation timestamps for refresh-cycle verification.
  Regression tests for this addition passed on the Pi (6/6);
  the related GitHub Actions jobs passed.

An independent **one-time 24-hour post-restart check** is scheduled for
November 12 at approximately 18:09 EST. Its acceptance criteria require
a continuously unchanged service start time/restart count, fresh Kasa
states, identity/registry integrity, bounded retention, service reachability,
and no functional regressions. A check the next day is not equivalent to
continuous instrumentation; interpret findings accordingly.

**Still pending before Phase 1 exit:** complete the one-day stability
interval, document any service/restart deviation, and determine whether
the six non-Kasa stale fields reflect sleeping/unreachable devices or
failed state-provider integration. The local backup remains on the
same physical Pi storage; off-device disaster recovery is not yet
established and requires a separately authorized storage destination.
