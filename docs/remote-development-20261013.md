# Remote development checkpoint — October 13, 2026

## Completed

Added `scripts/rehearse_duplicate_cleanup.py` and four regression tests.
The command opens its source read-only and creates a new destination through an
exclusive .partial file. It refuses existing output paths and source/output
identity. There is no production apply mode.

On the disposable copy, consolidation is one transaction. It uses the existing
exact-payload planner, preserves any referenced canonical ID, redirects observation
rows without changing their IDs or JSON, combines identity-key time bounds, and
preserves device timestamp bounds. Conflicting identity-key kinds or failed
conservation/foreign-key checks roll back the transform. Multiple protected IDs
block a group. Integrity checks run before and after the transform.

Four tests passed locally under Python with pytest 9.1.1:
- Observation payloads, canonical audit references, and identity timestamps survive.
- A conflict after partial progress rolls back the entire transaction.
- CLI leaves source bytes unchanged and refuses existing/same-file destinations.
- Multiple protected IDs prevent consolidation.

## Identity findings

The five exact-payload groups are LG TV mDNS observations: four groups reference
the QNED75BAA and one references the UT8000AUA. The two established multi-source TV
records have distinct MAC addresses and service identifiers, yet both have
accumulated both IPv4 addresses and both sets of IPv6 addresses.

This supports address contamination/history as the cause of ambiguous IP matching.
It does NOT authorize merging the two established records or assigning donors to
them by IP alone. Exact-group consolidation is only a rehearsal of data mechanics;
remaining identity ambiguity needs provenance review. No production records were
merged or deleted, and no physical devices were actuated.

## Not yet verified on the full snapshot

Remote Desktop Commander timed out during transfer. Consequently the rehearsal
has NOT run on the 2.86 GB verified backup. Do not treat any transfer .b64 file or
.partial file as a usable result.

The two code files and this checkpoint were committed through the GitHub connector.
The Pi worktree has not fetched these commits. Inspect its status and preserve
user changes before pulling with --ff-only. If a timed-out transfer created files,
compare them with the committed versions rather than overwrite blindly.

After connectivity returns, check free disk space (allow at least the backup size
plus working headroom), fetch the stabilization branch, then run:

```bash
cd /home/iotuser/iot-stabilization-20261012
/home/iotuser/project-iot-discovery/.venv/bin/python -m pytest -q tests/test_duplicate_rehearsal.py tests/test_duplicate_cleanup_plan.py
umask 077
python3 scripts/rehearse_duplicate_cleanup.py \
  /home/iotuser/iot-backups/verified-snapshot-20261012.sqlite3 \
  /home/iotuser/iot-backups/duplicate-rehearsal-20261013.sqlite3 \
  > /home/iotuser/iot-backups/duplicate-rehearsal-20261013-report.json
```

A successful report should account for every observation and identify remaining
shared-IP groups. The previously prepared plan proposes 11,300 within-group
redirects, potentially reducing 11,396 records to 96 on this snapshot copy.
Those are expected values, not a completed rehearsal result.

No runtime deployment or service restart is needed for these standalone tools.
CI remains a separate permission blocker; no workflow permission was bypassed.
