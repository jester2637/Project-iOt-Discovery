import importlib.util,sqlite3,stat
from pathlib import Path
import pytest
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("backup_sqlite",ROOT/"scripts"/"backup_sqlite.py")
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

def make_db(path):
 c=sqlite3.connect(path); c.executescript("""
 PRAGMA foreign_keys=ON;
 CREATE TABLE devices(id TEXT PRIMARY KEY);
 CREATE TABLE observations(id INTEGER PRIMARY KEY,device_id TEXT REFERENCES devices(id));
 CREATE TABLE identity_keys(identity_key TEXT,device_id TEXT REFERENCES devices(id));
 CREATE TABLE control_audit(id INTEGER PRIMARY KEY);
 CREATE TABLE observation_daily_summaries(day TEXT);
 INSERT INTO devices VALUES('d1');
 INSERT INTO observations VALUES(1,'d1');
 INSERT INTO identity_keys VALUES('k','d1');
 INSERT INTO control_audit VALUES(1);
 INSERT INTO observation_daily_summaries VALUES('2026-10-22');
 """); c.commit(); c.close()

def test_backup_is_verified_and_preserves_counts(tmp_path):
 src=tmp_path/"src.db"; dst=tmp_path/"dst.db"; make_db(src)
 result=m.backup(src,dst,pages=1,sleep_seconds=0)
 assert result["quick_check"]=="ok"
 assert result["counts"]["devices"]==1
 assert result["counts"]["observations"]==1
 with sqlite3.connect(dst) as c:
  assert c.execute("pragma quick_check").fetchone()==("ok",)

def test_refuses_overwrite_and_same_path(tmp_path):
 src=tmp_path/"src.db"; make_db(src)
 with pytest.raises(ValueError): m.backup(src,src,sleep_seconds=0)
 dst=tmp_path/"dst.db"; dst.write_text("existing")
 with pytest.raises(FileExistsError): m.backup(src,dst,sleep_seconds=0)

def test_automatic_retention_deletions_do_not_invalidate_online_backup(tmp_path,monkeypatch):
    src=tmp_path/"src.db"; dst=tmp_path/"dst.db"; make_db(src)
    original=m.scalar
    def simulate_concurrent_pruning(connection,sql):
        # A live source may shrink *after* the snapshot is taken.
        current=Path(connection.execute("PRAGMA database_list").fetchone()[2]).resolve()
        if current == src.resolve() and "COUNT(*)" in sql:
            return 0
        return original(connection,sql)
    monkeypatch.setattr(m,"scalar",simulate_concurrent_pruning)
    result=m.backup(src,dst,pages=1,sleep_seconds=0)
    assert result["counts"]["observations"]==1
    assert result["source_counts_after_backup"]["observations"]==0
    assert result["quick_check"]=="ok"
    assert dst.exists()


def test_backup_has_private_permissions(tmp_path):
    src=tmp_path/"src.db"; dst=tmp_path/"dst.db"; make_db(src)
    m.backup(src,dst,pages=1,sleep_seconds=0)
    assert stat.S_IMODE(dst.stat().st_mode)==0o600

def test_online_backup_stays_consistent_while_writer_deletes_wal_rows(tmp_path,monkeypatch):
    src=tmp_path/"src.db"; dst=tmp_path/"dst.db"; make_db(src)
    with sqlite3.connect(src) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        # Force at least a few pages in the online backup.
        writer.executemany(
            "INSERT INTO observations(id,device_id) VALUES(?,?)",
            [(i,'d1') for i in range(2,2002)],
        )
    previous_count=2001
    first=True
    real_sleep=m.time.sleep

    def mutate_source_after_first_snapshot_copy(seconds):
        nonlocal first
        if first:
            first=False
            with sqlite3.connect(src,timeout=5) as writer:
                writer.execute("DELETE FROM observations WHERE id>1")
        # No throttle required in this tiny regression database.
        return None

    monkeypatch.setattr(m.time,"sleep",mutate_source_after_first_snapshot_copy)
    result=m.backup(src,dst,pages=1,sleep_seconds=0.001)
    assert result["counts"]["observations"]==previous_count
    assert result["source_counts_after_backup"]["observations"]==1
    assert result["quick_check"]=="ok"
    assert result["foreign_key_errors"]==0


def test_keyboard_interrupt_removes_unverified_partial_destination(tmp_path,monkeypatch):
    src=tmp_path/"src.db"; dst=tmp_path/"dst.db"; make_db(src)
    def interrupt(_seconds):
        raise KeyboardInterrupt()
    monkeypatch.setattr(m.time,"sleep",interrupt)
    with pytest.raises(KeyboardInterrupt):
        m.backup(src,dst,pages=1,sleep_seconds=0.001)
    assert not dst.exists()
    assert src.exists()
