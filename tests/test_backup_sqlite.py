import importlib.util,sqlite3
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
