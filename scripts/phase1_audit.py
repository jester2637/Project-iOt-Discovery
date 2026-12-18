#!/usr/bin/env python3
"""Read-only Phase 1 SQLite baseline, retention sizing, and live-state freshness.

Does not instantiate SQLiteStore, change retention policy, prune rows, checkpoint
the WAL, vacuum, restart services or actuate devices. Only reads metadata and
aggregate counts; never prints device IDs, payloads, secrets, or state values.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


COUNT_TABLES = (
    "devices", "observations", "observation_daily_summaries",
    "identity_keys", "device_overrides", "live_state_fields",
    "control_audit", "control_review_decisions",
    "dynamic_executable_profiles",
)


def _scalar(db: sqlite3.Connection, statement: str, parameters: tuple = ()) -> Any:
    return db.execute(statement, parameters).fetchone()[0]


def _tables(db: sqlite3.Connection) -> set[str]:
    return {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    )}


def _iso_to_utc(raw: str) -> datetime:
    timestamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        # The persisted store is UTC; legacy naive values are interpreted as UTC.
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc)


def _source_freshness(db: sqlite3.Connection, now: datetime) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = defaultdict(
        lambda: {"fresh": 0, "stale": 0, "invalid_time": 0}
    )
    for source, observed_at, stale_after in db.execute(
        "SELECT source, observed_at, stale_after_seconds FROM live_state_fields"
    ):
        label = str(source)
        try:
            observed = _iso_to_utc(observed_at)
            threshold = float(stale_after)
            if not math.isfinite(threshold) or threshold <= 0:
                raise ValueError("invalid freshness threshold")
            age = (now - observed).total_seconds()
            state = "fresh" if 0 <= age <= threshold else "stale"
        except (ValueError, TypeError, OverflowError):
            state = "invalid_time"
        counts[label][state] += 1
    return dict(sorted(counts.items()))


def audit(
    path: Path,
    *,
    now: datetime | None = None,
    raw_days: int = 7,
    summary_days: int = 365,
    include_quick_check: bool = False,
) -> dict[str, Any]:
    if not 1 <= raw_days <= summary_days <= 3650:
        raise ValueError("Require 1 <= raw_days <= summary_days <= 3650")
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    source = path.expanduser().resolve(strict=True)
    if not source.is_file():
        raise ValueError("SQLite source must be a regular file")

    # SQLite read-only URI; no creation of an empty database if path is wrong.
    db = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=5.0)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA busy_timeout=3000")
        tables = _tables(db)
        missing = {"observations", "devices", "live_state_fields"} - tables
        if missing:
            raise ValueError("Not a Project IoT database; missing tables: " +
                             ", ".join(sorted(missing)))

        page_size = int(_scalar(db, "PRAGMA page_size"))
        page_count = int(_scalar(db, "PRAGMA page_count"))
        free_pages = int(_scalar(db, "PRAGMA freelist_count"))
        disk = shutil.disk_usage(source.parent)
        wal = source.with_name(source.name + "-wal")
        schema = int(_scalar(db, "PRAGMA schema_version"))
        counts = {name: int(_scalar(db, f'SELECT COUNT(*) FROM "{name}"'))
                  for name in COUNT_TABLES if name in tables}
        cutoff = (current - timedelta(days=raw_days)).isoformat()
        summary_cutoff = (current - timedelta(days=summary_days)).date().isoformat()
        expired_observations = int(_scalar(
            db, "SELECT COUNT(*) FROM observations "
                "WHERE julianday(observed_at) < julianday(?)", (cutoff,)
        ))
        expired_summaries = (
            int(_scalar(db, "SELECT COUNT(*) FROM observation_daily_summaries WHERE day < ?",
                        (summary_cutoff,)))
            if "observation_daily_summaries" in tables else None
        )
        oldest = db.execute(
            "SELECT observed_at FROM observations "
            "WHERE julianday(observed_at) IS NOT NULL "
            "ORDER BY julianday(observed_at), id LIMIT 1"
        ).fetchone()
        newest = db.execute(
            "SELECT observed_at FROM observations "
            "WHERE julianday(observed_at) IS NOT NULL "
            "ORDER BY julianday(observed_at) DESC, id DESC LIMIT 1"
        ).fetchone()
        source_counts = [
            {"source": str(source_name), "count": int(count)}
            for source_name, count in db.execute(
                "SELECT source, COUNT(*) FROM observations GROUP BY source ORDER BY source"
            )
        ]
        metadata: dict[str, str] = {}
        if "schema_meta" in tables:
            metadata = {
                row[0]: row[1] for row in db.execute(
                    "SELECT key, value FROM schema_meta "
                    "WHERE key IN ('observations_pruned_total',"
                    "'retention_last_success','retention_last_error')"
                )
            }
        freshness = _source_freshness(db, current)
        state_time_windows = {
            str(source_name): {
                "oldest_observed_at": oldest_at,
                "newest_observed_at": newest_at,
            }
            for source_name, oldest_at, newest_at in db.execute(
                "SELECT source, MIN(observed_at), MAX(observed_at) "
                "FROM live_state_fields GROUP BY source ORDER BY source"
            )
        }
        result: dict[str, Any] = {
            "read_only": True,
            "collected_at_utc": current.isoformat(),
            "sqlite_schema_version": schema,
            "main_db_bytes": source.stat().st_size,
            "wal_bytes": wal.stat().st_size if wal.exists() else 0,
            "sqlite_allocated_bytes": page_count * page_size,
            "sqlite_reusable_bytes": free_pages * page_size,
            "sqlite_approximately_used_bytes": (page_count - free_pages) * page_size,
            "free_disk_bytes": disk.free,
            "retention_cutoffs_assumed": {
                "raw_days": raw_days, "summary_days": summary_days,
                "warning": "CLI assumptions only; verify running systemd policy separately",
            },
            "table_counts": counts,
            "expired_raw_rows_at_assumed_cutoff": expired_observations,
            "expired_summary_rows_at_assumed_cutoff": expired_summaries,
            "oldest_raw_observed_at": oldest[0] if oldest else None,
            "newest_raw_observed_at": newest[0] if newest else None,
            "raw_counts_by_source": source_counts,
            "retention_last_success": metadata.get("retention_last_success"),
            "retention_last_error": metadata.get("retention_last_error"),
            "observations_pruned_total": metadata.get("observations_pruned_total"),
            "state_fields_by_source": freshness,
            "state_time_windows_by_source": state_time_windows,
            "state_fields_total": sum(sum(v.values()) for v in freshness.values()),
            "state_fields_fresh": sum(v["fresh"] for v in freshness.values()),
            "state_fields_stale": sum(v["stale"] for v in freshness.values()),
            "state_fields_invalid_time": sum(v["invalid_time"] for v in freshness.values()),
        }
        if include_quick_check:
            result["sqlite_quick_check"] = _scalar(db, "PRAGMA quick_check")
        return result
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sqlite_path", type=Path)
    parser.add_argument("--raw-days", type=int, default=7)
    parser.add_argument("--summary-days", type=int, default=365)
    parser.add_argument(
        "--quick-check", action="store_true",
        help="Run an additional potentially expensive read-only SQLite quick_check",
    )
    args = parser.parse_args()
    try:
        data = audit(args.sqlite_path, raw_days=args.raw_days,
                     summary_days=args.summary_days,
                     include_quick_check=args.quick_check)
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"Phase 1 audit failed without changing SQLite: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(data, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
