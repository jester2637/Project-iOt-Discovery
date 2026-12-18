import importlib.util,json,sqlite3
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("orphan_plan",ROOT/"scripts"/"plan_mdns_orphan_reconciliation.py")
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

SERVICE={"service_type":"_display._tcp.local.","name":"Living TV","host":"living-tv.local","port":3000,"properties":{}}

def record(device_id, *, strong=False, ip="192.0.2.10", sources=None, service=None):
    return {
        "id":device_id,"created_at":"2026-01-01T00:00:00+00:00","last_seen":"2026-01-01T00:00:00+00:00",
        "names":["Living TV"],"ip_addresses":[ip] if ip else [],
        "mac_addresses":["00:00:00:00:00:01"] if strong else [],
        "ble_addresses":[],"service_ids":["uuid:living"] if strong else [],
        "vendor":None,"model":None,"device_type":None,"area":None,
        "services":[service or SERVICE],"capabilities":[],"sources":sources or ["mdns"],
        "confidence":.95 if strong else .6,"category":"unknown","category_confidence":0,
        "category_evidence":[],"metadata":{},
    }

def db():
    c=sqlite3.connect(":memory:")
    c.execute("CREATE TABLE devices(id TEXT PRIMARY KEY,created_at TEXT,record_json TEXT)")
    c.execute("CREATE TABLE observations(device_id TEXT)")
    c.execute("CREATE TABLE identity_keys(device_id TEXT)")
    c.execute("CREATE TABLE observation_daily_summaries(device_id TEXT)")
    c.execute("CREATE TABLE protected(event_json TEXT)")
    return c

def add(c,r,created="2026-01-01"):
    c.execute("INSERT INTO devices VALUES(?,?,?)",(r["id"],created,json.dumps(r)))

def test_maps_covered_weak_record_to_one_strong_anchor():
    c=db(); add(c,record("strong",strong=True,sources=["neighbor","mdns"])); add(c,record("weak"))
    c.execute("INSERT INTO identity_keys VALUES('weak')")
    c.execute("INSERT INTO observation_daily_summaries VALUES('weak')")
    p=m.build_plan(c)
    assert p["redirects"]=={"weak":"strong"}
    assert p["mappings"][0]["history_rows_to_preserve"]=={"identity_keys":1,"observation_daily_summaries":1}

def test_requires_ip_corroboration():
    c=db(); add(c,record("strong",strong=True,ip="192.0.2.20",sources=["neighbor","mdns"])); add(c,record("weak"))
    p=m.build_plan(c)
    assert p["redirect_count"]==0
    assert p["mappings"][0]["status"]=="blocked_no_ip_corroboration"

def test_multiple_strong_anchors_block():
    c=db(); add(c,record("strong-a",strong=True,sources=["neighbor","mdns"]))
    b=record("strong-b",strong=True,sources=["neighbor","mdns"]); b["mac_addresses"]=["00:00:00:00:00:02"]; b["service_ids"]=["uuid:other"]; add(c,b)
    add(c,record("weak"))
    p=m.build_plan(c)
    assert p["redirect_count"]==0
    assert p["mappings"][0]["status"]=="blocked_multiple_strong_anchors"

def test_protected_reference_blocks():
    c=db(); add(c,record("strong",strong=True,sources=["neighbor","mdns"])); add(c,record("weak"))
    c.execute("INSERT INTO protected VALUES(?)",(json.dumps({"device_id":"weak"}),))
    p=m.build_plan(c)
    assert p["redirect_count"]==0
    assert p["mappings"][0]["status"]=="blocked_protected_references"
    assert p["mappings"][0]["protected_references"]==["protected"]
