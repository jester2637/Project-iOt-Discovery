"""Phase 1 backup gate defaults to no writes and only creates verified private copies."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "phase1_backup_gate.py"


def make_db(path: Path):
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE devices (id TEXT PRIMARY KEY);
        CREATE TABLE observations (id INTEGER PRIMARY KEY, device_id TEXT);
        CREATE TABLE identity_keys (identity_key TEXT, device_id TEXT);
        CREATE TABLE control_audit (id INTEGER PRIMARY KEY);
        CREATE TABLE observation_daily_summaries (day TEXT);
        INSERT INTO devices VALUES ('d1');
        INSERT INTO observations VALUES (1, 'd1');
        INSERT INTO identity_keys VALUES ('key', 'd1');
        INSERT INTO control_audit VALUES (1);
        INSERT INTO observation_daily_summaries VALUES ('2026-11-11');
        """
    )
    con.commit()
    con.close()


def run(source, directory, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--source", str(source),
         "--output-dir", str(directory), *args],
        text=True, capture_output=True, check=False,
    )


def test_default_dry_run_does_not_create_backup_directory(tmp_path):
    source = tmp_path / "db.sqlite3"
    make_db(source)
    out = tmp_path / "private-backups"
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    result = run(source, out)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["mode"] == "dry-run"
    assert payload["backup_created"] is False
    assert not out.exists()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before


def test_execute_verifies_private_copy_and_preserves_source(tmp_path):
    source = tmp_path / "db.sqlite3"
    make_db(source)
    out = tmp_path / "private-backups"
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    result = run(source, out, "--execute")
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    backup = Path(payload["backup_destination"])
    assert payload["verification"]["quick_check"] == "ok"
    assert payload["verification"]["counts"]["observations"] == 1
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before


def test_missing_database_does_not_create_artifacts(tmp_path):
    result = run(tmp_path / "missing.db", tmp_path / "backups", "--execute")
    assert result.returncode != 0
    assert not (tmp_path / "backups").exists()
