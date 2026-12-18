import importlib.util,json,sqlite3
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[1]
def load(name,file):
    spec=importlib.util.spec_from_file_location(name,ROOT/"scripts"/file)
    module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module); return module
planner=load("orphan_plan_apply_test","plan_mdns_orphan_reconciliation.py")
applymod=load("orphan_apply_test","apply_mdns_orphan_reconciliation.py")

SERVICE={"service_type":"_display._tcp.local.","name":"Living TV","host":"living-tv.local","port":3000,"properties":{}}

def record(device_id,strong=False):
    return {
        "id":device_id,"created_at":"2026-01-01T00:00:00+00:00","last_seen":"2026-01-02T00:00:00+00:00",
        "names":["Living TV"],"ip_addresses":["192.0.2.10"],
        "mac_addresses":["00:00:00:00:00:01"] if strong else [],
        "ble_addresses":[],"service_ids":["uuid:living"] if strong else [],
        "vendor":None,"model":None,"device_type":None,"area":None,"services":[SERVICE],
        "capabilities":[],"sources":["neighbor","mdns"] if strong else ["mdns"],
        "confidence":.95 if strong else .6,"category":"unknown","category_confidence":0,
        "category_evidence":[],"metadata":{},
    }

def db():
    c=sqlite3.connect(":memory:"); c.execute("PRAGMA foreign_keys=ON")
    c.execute("CREATE TABLE devices(id TEXT PRIMARY KEY,created_at TEXT,last_seen TEXT,record_json TEXT)")
    c.execute("CREATE TABLE observations(id INTEGER PRIMARY KEY,device_id TEXT REFERENCES devices(id) ON DELETE CASCADE,source TEXT,observed_at TEXT,observation_json TEXT)")
    c.execute("CREATE TABLE identity_keys(identity_key TEXT,kind TEXT,device_id TEXT REFERENCES devices(id) ON DELETE CASCADE,first_seen TEXT,last_seen TEXT,PRIMARY KEY(identity_key,device_id))")
    c.execute("CREATE TABLE observation_daily_summaries(day TEXT,device_id TEXT REFERENCES devices(id) ON DELETE CASCADE,source TEXT,observation_count INTEGER,first_seen TEXT,last_seen TEXT,PRIMARY KEY(day,device_id,source))")
    c.execute("CREATE TABLE control_audit(id INTEGER PRIMARY KEY,device_id TEXT)")
    c.execute("CREATE TABLE protected(event_json TEXT)")
    for r in (record("strong",True),record("weak")):
        c.execute("INSERT INTO devices VALUES(?,?,?,?)",(r["id"],r["created_at"],r["last_seen"],json.dumps(r)))
    c.execute("INSERT INTO observations VALUES(1,'weak','mdns','2026-01-01','{}')")
    c.execute("INSERT INTO identity_keys VALUES('ip:192.0.2.10','ip','strong','2026-01-02','2026-01-03')")
    c.execute("INSERT INTO identity_keys VALUES('ip:192.0.2.10','ip','weak','2026-01-01','2026-01-04')")
    c.execute("INSERT INTO observation_daily_summaries VALUES('2026-01-01','strong','mdns',2,'2026-01-01T01:00','2026-01-01T02:00')")
    c.execute("INSERT INTO observation_daily_summaries VALUES('2026-01-01','weak','mdns',3,'2026-01-01T00:30','2026-01-01T03:00')")
    c.execute("INSERT INTO control_audit VALUES(1,'strong')")
    c.commit(); return c

def test_apply_preserves_history_and_coalesces_ranges():
    c=db(); plan=planner.build_plan(c); result=applymod.apply(c,plan)
    assert result["redirects_applied"]==1
    assert result["observations_moved"]==1
    assert result["identity_keys_coalesced"]==1
    assert result["summaries_coalesced"]==1
    assert c.execute("select count(*) from devices").fetchone()[0]==1
    assert c.execute("select device_id from observations").fetchone()[0]=="strong"
    assert c.execute("select first_seen,last_seen from identity_keys").fetchone()==("2026-01-01","2026-01-04")
    assert c.execute("select observation_count,first_seen,last_seen from observation_daily_summaries").fetchone()==(5,"2026-01-01T00:30","2026-01-01T03:00")
    assert c.execute("select count(*) from control_audit").fetchone()[0]==1
    assert list(c.execute("pragma foreign_key_check"))==[]

def test_stale_plan_rejected_without_mutation():
    c=db(); plan=planner.build_plan(c)
    c.execute("update devices set record_json=replace(record_json,'Living TV','Changed TV') where id='weak'"); c.commit()
    before=c.execute("select count(*) from devices").fetchone()[0]
    with pytest.raises(RuntimeError,match="no longer matches"):
        applymod.apply(c,plan)
    assert c.execute("select count(*) from devices").fetchone()[0]==before

def test_protected_candidate_has_no_redirect_to_apply():
    c=db(); c.execute("insert into protected values(?)",(json.dumps({"device":"weak"}),)); c.commit()
    plan=planner.build_plan(c)
    assert plan["redirect_count"]==0
    assert applymod.apply(c,plan)["redirects_applied"]==0
    assert c.execute("select count(*) from devices").fetchone()[0]==2
