import importlib.util, json, sqlite3
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[1]
def mod(name,file):
 s=importlib.util.spec_from_file_location(name,ROOT/"scripts"/file); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
planner=mod("dupplanner_apply_test","plan_duplicate_cleanup.py")
applymod=mod("dupapply_test","apply_duplicate_cleanup.py")

def db():
 c=sqlite3.connect(":memory:")
 c.execute("PRAGMA foreign_keys=ON")
 c.execute("CREATE TABLE devices(id TEXT PRIMARY KEY,created_at TEXT,last_seen TEXT,record_json TEXT)")
 c.execute("CREATE TABLE observations(id INTEGER PRIMARY KEY,device_id TEXT REFERENCES devices(id) ON DELETE CASCADE,source TEXT,observed_at TEXT,observation_json TEXT)")
 c.execute("CREATE TABLE identity_keys(identity_key TEXT,kind TEXT,device_id TEXT REFERENCES devices(id) ON DELETE CASCADE,first_seen TEXT,last_seen TEXT,PRIMARY KEY(identity_key,device_id))")
 c.execute("CREATE TABLE observation_daily_summaries(day TEXT,device_id TEXT REFERENCES devices(id) ON DELETE CASCADE,source TEXT,observation_count INTEGER,first_seen TEXT,last_seen TEXT,PRIMARY KEY(day,device_id,source))")
 c.execute("CREATE TABLE lineage(event_json TEXT)")
 for i in range(3):
  r={"id":f"d{i}","sources":["mdns"],"names":["same"],"created_at":str(i),"last_seen":str(i)}
  c.execute("INSERT INTO devices VALUES(?,?,?,?)",(f"d{i}",str(i),str(i),json.dumps(r)))
  c.execute("INSERT INTO observations VALUES(?,?,?,?,?)",(i+1,f"d{i}","mdns",str(i),"{}"))
 c.execute("INSERT INTO identity_keys VALUES(?,?,?,?,?)",("shared","mdns", "d0","1","2"))
 c.execute("INSERT INTO identity_keys VALUES(?,?,?,?,?)",("shared","mdns", "d1","0","3"))
 c.execute("INSERT INTO identity_keys VALUES(?,?,?,?,?)",("unique","mdns", "d2","2","4"))
 c.execute("INSERT INTO observation_daily_summaries VALUES(?,?,?,?,?,?)",("2026-10-01","d0","mdns",2,"1","2"))
 c.execute("INSERT INTO observation_daily_summaries VALUES(?,?,?,?,?,?)",("2026-10-01","d1","mdns",3,"0","3"))
 c.execute("INSERT INTO observation_daily_summaries VALUES(?,?,?,?,?,?)",("2026-10-02","d2","mdns",4,"2","4"))
 c.commit(); return c

def test_apply_preserves_observations_and_coalesces_identity_ranges():
 c=db(); plan=planner.build_plan(c); result=applymod.apply(c,plan)
 assert result["redirects_applied"]==2
 assert c.execute("select count(*) from devices").fetchone()[0]==1
 assert c.execute("select count(*) from observations").fetchone()[0]==3
 canon=plan["groups"][0]["canonical_id"]
 assert c.execute("select count(*) from observations where device_id=?",(canon,)).fetchone()[0]==3
 assert c.execute("select first_seen,last_seen from identity_keys where identity_key='shared' and device_id=?",(canon,)).fetchone()==("0","3")
 assert c.execute("select count(*) from identity_keys").fetchone()[0]==2
 assert c.execute("select sum(observation_count) from observation_daily_summaries").fetchone()[0]==9
 assert c.execute("select observation_count,first_seen,last_seen from observation_daily_summaries where day='2026-10-01' and device_id=? and source='mdns'",(canon,)).fetchone()==(5,"0","3")
 assert c.execute("select count(*) from observation_daily_summaries where device_id!=?",(canon,)).fetchone()[0]==0
 assert list(c.execute("pragma foreign_key_check"))==[]

def test_stale_plan_is_rejected_without_mutation():
 c=db(); plan=planner.build_plan(c)
 before=c.execute("select count(*) from devices").fetchone()[0]
 c.execute("update devices set record_json=replace(record_json,'same','changed') where id='d2'"); c.commit()
 with pytest.raises(RuntimeError,match="no longer matches"):
  applymod.apply(c,plan)
 assert c.execute("select count(*) from devices").fetchone()[0]==before

def test_protected_reference_plan_keeps_referenced_id_as_canonical():
 c=db(); c.execute("insert into lineage values(?)",(json.dumps({"device":"d2"}),)); c.commit()
 plan=planner.build_plan(c); assert plan["groups"][0]["canonical_id"]=="d2"
 result=applymod.apply(c,plan); assert result["redirects_applied"]==2
 assert c.execute("select id from devices").fetchone()[0]=="d2"


def test_open_database_guard_detects_other_process_fd(tmp_path, monkeypatch):
    target=tmp_path/"live.db"; target.write_text("")
    proc=tmp_path/"proc"; (proc/"999"/"fd").mkdir(parents=True)
    (proc/"999"/"fd"/"3").symlink_to(target)
    real_path=applymod.Path
    class FakePath(type(real_path())):
        pass
    # Patch only the /proc lookup while preserving normal Path behavior.
    original=applymod.Path
    def path_factory(value):
        if value=="/proc":
            return proc
        return original(value)
    monkeypatch.setattr(applymod,"Path",path_factory)
    monkeypatch.setattr(applymod.os,"getpid",lambda:123)
    with pytest.raises(RuntimeError,match="open by process 999"):
        applymod.refuse_if_database_open_by_other_process(target)
