import importlib.util,json,sqlite3
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[1]
def load(name,file):
    spec=importlib.util.spec_from_file_location(name,ROOT/"scripts"/file)
    module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module); return module
planner=load("vc_plan_test","plan_vendor_cloud_override_upgrade.py")
applymod=load("vc_apply_test","apply_vendor_cloud_override_upgrade.py")

def db(note="User-confirmed Blink mapping: camera_id 1"):
    c=sqlite3.connect(":memory:")
    c.execute("CREATE TABLE devices(id TEXT PRIMARY KEY,record_json TEXT)")
    c.execute("""CREATE TABLE device_overrides(
        device_id TEXT PRIMARY KEY,name TEXT,category TEXT,device_type TEXT,area TEXT,
        capabilities_json TEXT,note TEXT,updated_at TEXT)""")
    record={"id":"blink-1","vendor":"Amazon Technologies Inc.","device_type":"network_camera",
            "capabilities":["camera.video"],"metadata":{"override":{"note":note}}}
    c.execute("INSERT INTO devices VALUES(?,?)",("blink-1",json.dumps(record)))
    c.execute("INSERT INTO device_overrides VALUES(?,?,?,?,?,?,?,?)",
              ("blink-1","Garage","security","network_camera",None,json.dumps(["camera.video"]),note,"old"))
    c.commit(); return c

def test_plan_accepts_only_explicit_confirmed_blink_mapping():
    c=db(); plan=planner.build_plan(c)
    assert plan["candidate_count"]==1 and plan["blocked_count"]==0
    assert plan["candidates"][0]["after_capabilities"]==["camera.provider.blink","camera.video"]

def test_nonconfirmed_note_is_not_candidate():
    c=db("camera in garage"); plan=planner.build_plan(c)
    assert plan["candidate_count"]==0 and plan["blocked_count"]==0

def test_confirmed_mapping_with_wrong_vendor_blocks():
    c=db(); record=json.loads(c.execute("select record_json from devices").fetchone()[0])
    record["vendor"]="Generic Vendor"; c.execute("update devices set record_json=?",(json.dumps(record),)); c.commit()
    plan=planner.build_plan(c)
    assert plan["candidate_count"]==0 and plan["blocked"][0]["reason"]=="unexpected_vendor"

def test_apply_preserves_override_and_adds_only_provider_capability():
    c=db(); plan=planner.build_plan(c); result=applymod.apply_plan(c,plan)
    assert result["upgraded"]==1
    row=c.execute("select name,category,device_type,capabilities_json,note from device_overrides").fetchone()
    assert row[:3]==("Garage","security","network_camera")
    assert set(json.loads(row[3]))=={"camera.video","camera.provider.blink"}
    assert row[4].startswith(planner.BLINK_NOTE_PREFIX)
    record=json.loads(c.execute("select record_json from devices").fetchone()[0])
    assert set(record["capabilities"])=={"camera.video","camera.provider.blink"}
    assert planner.build_plan(c)["candidate_count"]==0

def test_stale_plan_refuses_without_mutation():
    c=db(); plan=planner.build_plan(c)
    c.execute("update device_overrides set note='changed'"); c.commit()
    before=c.execute("select capabilities_json from device_overrides").fetchone()[0]
    with pytest.raises(RuntimeError,match="no longer matches"): applymod.apply_plan(c,plan)
    assert c.execute("select capabilities_json from device_overrides").fetchone()[0]==before
