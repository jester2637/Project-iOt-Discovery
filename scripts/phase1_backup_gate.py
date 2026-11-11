#!/usr/bin/env python3
"""Safety-gated Phase 1 online backup of the Project IoT SQLite registry.

Default is NO-WRITE planning. --execute creates one private, verified SQLite
backup through the existing backup_sqlite.py utility. Never prunes, VACUUMs,
checkpoints WAL, stops services, or edits production state.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from backup_sqlite import backup


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = Path.home() / "iot-backups"


def plan(source: Path, out_dir: Path, *, when: datetime | None = None) -> dict:
    src = source.expanduser().resolve(strict=True)
    if not src.is_file():
        raise ValueError("Source must be an existing SQLite database file")
    out = out_dir.expanduser().resolve()
    repo = REPOSITORY_ROOT.resolve()
    if out == repo or repo in out.parents:
        raise ValueError("Backup destination must be outside the repository")
    if out == src.parent:
        raise ValueError("Backup destination must be outside the live data directory")
    parent = out
    while not parent.exists():
        if parent == parent.parent:
            raise ValueError("No existing parent directory for backup")
        parent = parent.parent
    if not parent.is_dir():
        raise ValueError("Backup parent is not a directory")
    disk = shutil.disk_usage(parent)
    source_bytes = src.stat().st_size
    wal = src.with_name(src.name + "-wal")
    wal_bytes = wal.stat().st_size if wal.exists() else 0
    reserve = max(2 * (source_bytes + wal_bytes), 2 * 1024**3)
    if disk.free < reserve:
        raise ValueError(
            "Insufficient free space for safe backup; require at least "
            f"{reserve} bytes, have {disk.free}"
        )
    timestamp = (when or datetime.now(timezone.utc)).astimezone(timezone.utc)
    target = out / ("phase1-" + timestamp.strftime("%Y%m%dT%H%M%SZ") + ".sqlite3")
    if target.exists():
        raise FileExistsError("Refusing to overwrite an existing backup")
    return {
        "live_database": str(src),
        "backup_destination": str(target),
        "live_database_bytes": source_bytes,
        "live_wal_bytes": wal_bytes,
        "free_destination_disk_bytes": disk.free,
        "minimum_free_bytes": reserve,
        "safe_to_attempt": True,
        "production_database_will_not_be_modified": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", type=Path, required=True,
        help="Absolute path to the existing live SQLite file; required when running from a detached worktree",
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument(
        "--execute", action="store_true",
        help="Actually create the new verified backup; default is dry run only",
    )
    args = parser.parse_args()
    try:
        status = plan(args.source, args.output_dir)
        if not args.execute:
            print(json.dumps({**status, "mode": "dry-run", "backup_created": False},
                             indent=2, sort_keys=True))
            return 0
        # umask applies to the directory and the SQLite backup during creation.
        os.umask(0o077)
        destination = Path(status["backup_destination"])
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Phase 1 uses larger bounded pages and minimal throttling because the
        # 4 GiB allocated database remains writable during this snapshot.
        result = backup(Path(status["live_database"]), destination,
                        pages=2048, sleep_seconds=0.003)
        print(json.dumps({
            **status, "mode": "executed", "backup_created": True,
            "verification": result,
        }, indent=2, sort_keys=True))
        return 0
    except (OSError, ValueError, OverflowError, RuntimeError) as exc:
        print(f"Phase 1 backup refused/failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
