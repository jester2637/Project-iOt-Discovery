#!/usr/bin/env python3
"""Offline transactional application of a reviewed vendor-cloud override upgrade plan."""
import argparse
from datetime import datetime,timezone
import importlib.util
import json
import os
from pathlib import Path
import sqlite3

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location("vendor_cloud_override_plan",HERE/"plan_vendor_cloud_override_upgrade.py")
planner=importlib.util.module_from_spec(spec); spec.loader.exec_module(planner)

def normalized(plan): return {k:v for k,v in plan.items() if k!="requirements_before_apply"}

def refuse_if_database_open_by_other_process(database):
    target=database.resolve(); me=os.getpid(); proc=Path("/proc")
    if not proc.exists(): return
    for entry in proc.iterdir():
        if not entry.name.isdigit() or int(entry.name)==me: continue
        try: fds=list((entry/"fd").iterdir())
        except (PermissionError,FileNotFoundError,ProcessLookupError): continue
        for fd in fds:
            try: opened=fd.resolve()
            except (PermissionError,FileNotFoundError,ProcessLookupError,OSError): continue
            if opened==target:
                raise RuntimeError(f"Database is open by process {entry.name}; stop the service before apply")

def load_plan(path):
    data=json.loads(Path(path).read_text())
    if data.get("format_version")!=1 or not data.get("read_only"):
        raise ValueError("Unsupported vendor-cloud override plan")
    return data

def apply_plan(connection,reviewed):
    current=planner.build_plan(connection)
    if normalized(current)!=normalized(reviewed):
        raise RuntimeError("Current database no longer matches reviewed vendor-cloud override plan")
    if reviewed.get("blocked_count"):
        raise RuntimeError("Reviewed plan contains blocked legacy vendor-cloud overrides")
    candidates=list(reviewed.get("candidates") or [])
    if len(candidates)!=int(reviewed.get("candidate_count",0)):
        raise RuntimeError("Candidate count mismatch")
    if not candidates: return {"upgraded":0}
    connection.execute("BEGIN IMMEDIATE")
    try:
        for item in candidates:
            device_id=item["device_id"]
            row=connection.execute("SELECT capabilities_json FROM device_overrides WHERE device_id=?",(device_id,)).fetchone()
            if row is None: raise RuntimeError(f"Missing override: {device_id}")
            caps=set(json.loads(row[0] or "[]")); caps.add(planner.BLINK_CAPABILITY)
            connection.execute(
                "UPDATE device_overrides SET capabilities_json=?,updated_at=? WHERE device_id=?",
                (json.dumps(sorted(caps)),datetime.now(timezone.utc).isoformat(),device_id),
            )
            drow=connection.execute("SELECT record_json FROM devices WHERE id=?",(device_id,)).fetchone()
            if drow is None: raise RuntimeError(f"Missing device record: {device_id}")
            record=json.loads(drow[0]); current_caps=set(record.get("capabilities") or [])
            current_caps.add(planner.BLINK_CAPABILITY); record["capabilities"]=sorted(current_caps)
            connection.execute("UPDATE devices SET record_json=? WHERE id=?",
                               (json.dumps(record,separators=(",",":")),device_id))
        after=planner.build_plan(connection)
        if after["candidate_count"]!=0 or after["blocked_count"]!=0:
            raise RuntimeError("Vendor-cloud override migration did not converge")
        connection.commit()
    except Exception:
        connection.rollback(); raise
    return {"upgraded":len(candidates),"provider_id":"blink","capability":planner.BLINK_CAPABILITY}

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("database",type=Path); ap.add_argument("reviewed_plan",type=Path); ap.add_argument("--apply",action="store_true")
    args=ap.parse_args()
    if not args.apply: raise SystemExit("Refusing to modify database without --apply")
    reviewed=load_plan(args.reviewed_plan); refuse_if_database_open_by_other_process(args.database)
    with sqlite3.connect(args.database) as c:
        c.execute("PRAGMA foreign_keys=ON"); print(json.dumps(apply_plan(c,reviewed),sort_keys=True))
if __name__=="__main__": main()
