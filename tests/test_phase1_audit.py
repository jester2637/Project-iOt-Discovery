"""Phase 1 diagnostic is read-only, bounded to metadata, and reports freshness by source."""
from __future__ import annotations

import hashlib
import importlib.util
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "phase1_audit.py"
SPEC = importlib.util.spec_from_file_location("phase1_audit", MODULE_PATH)
assert SPEC and SPEC.loader
audit_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit_module)
NOW = datetime(2026, 11, 11, 7, 0, tzinfo=timezone.utc)


def make_db(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE devices (id TEXT PRIMARY KEY);
        CREATE TABLE observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT, device_id TEXT,
            source TEXT, observed_at TEXT, observation_json TEXT
        );
        CREATE INDEX idx_observations_retention_time
            ON observations(julianday(observed_at), id);
        CREATE TABLE observation_daily_summaries (
            day TEXT, device_id TEXT, source TEXT, observation_count INTEGER
        );
        CREATE TABLE live_state_fields (
            device_id TEXT, state_key TEXT, source TEXT,
            observed_at TEXT, stale_after_seconds REAL, value_json TEXT
        );
        CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT);
        INSERT INTO devices VALUES ('device-secret-id');
        INSERT INTO schema_meta VALUES ('observations_pruned_total','100');
        INSERT INTO schema_meta VALUES ('retention_last_success','2026-11-10T01:00:00+00:00');
        """
    )
    older = NOW - timedelta(days=12)
    recent = NOW - timedelta(hours=1)
    con.executemany(
        "INSERT INTO observations(device_id,source,observed_at,observation_json) "
        "VALUES(?,?,?,?)",
        [
            ("device-secret-id", "kasa", older.isoformat(), '{"secret":"unprinted"}'),
            ("device-secret-id", "mdns", recent.isoformat(), '{"secret":"unprinted"}'),
        ],
    )
    con.execute(
        "INSERT INTO observation_daily_summaries VALUES(?,?,?,?)",
        ("2025-10-01", "device-secret-id", "kasa", 10),
    )
    con.executemany(
        "INSERT INTO live_state_fields VALUES(?,?,?,?,?,?)",
        [
            ("device-secret-id", "power.on", "kasa-local",
             (NOW - timedelta(seconds=30)).isoformat(), 300, "true"),
            ("device-secret-id", "media.status", "lg-webos-ssap",
             (NOW - timedelta(days=3)).isoformat(), 300, '"inactive"'),
            ("device-secret-id", "bad-time", "broken",
             "this is not a date", 300, "0"),
        ],
    )
    con.commit()
    con.close()


def test_read_only_expiry_and_freshness_are_correct(tmp_path):
    db = tmp_path / "device-registry.sqlite3"
    make_db(db)
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    result = audit_module.audit(db, now=NOW, include_quick_check=True)
    after = hashlib.sha256(db.read_bytes()).hexdigest()
    assert before == after
    assert result["read_only"] is True
    assert result["sqlite_quick_check"] == "ok"
    assert result["table_counts"]["devices"] == 1
    assert result["table_counts"]["observations"] == 2
    assert result["expired_raw_rows_at_assumed_cutoff"] == 1
    assert result["expired_summary_rows_at_assumed_cutoff"] == 1
    assert result["state_fields_total"] == 3
    assert result["state_fields_fresh"] == 1
    assert result["state_fields_stale"] == 1
    assert result["state_fields_invalid_time"] == 1
    assert result["state_time_windows_by_source"]["kasa-local"]["newest_observed_at"] == (
        NOW - timedelta(seconds=30)
    ).isoformat()
    assert result["state_time_windows_by_source"]["lg-webos-ssap"]["oldest_observed_at"] == (
        NOW - timedelta(days=3)
    ).isoformat()
    assert result["raw_counts_by_source"] == [
        {"source": "kasa", "count": 1},
        {"source": "mdns", "count": 1},
    ]
    assert result["observations_pruned_total"] == "100"
    # No payload, stable identifier, or device value is returned.
    assert "device-secret-id" not in str(result)
    assert "unprinted" not in str(result)


def test_missing_file_refuses_create(tmp_path):
    missing = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        audit_module.audit(missing, now=NOW)
    assert not missing.exists()


def test_unrecognized_database_refused(tmp_path):
    db = tmp_path / "empty.db"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE other (id INTEGER)")
    with pytest.raises(ValueError, match="missing tables"):
        audit_module.audit(db, now=NOW)


@pytest.mark.parametrize("raw,summary", [(0, 365), (30, 7), (3651, 3651)])
def test_bad_retention_assumption_rejected(raw, summary, tmp_path):
    with pytest.raises(ValueError):
        audit_module.audit(tmp_path / "missing.db", now=NOW,
                           raw_days=raw, summary_days=summary)
