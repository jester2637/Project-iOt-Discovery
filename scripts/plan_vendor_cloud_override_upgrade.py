#!/usr/bin/env python3
"""Read-only planner for upgrading legacy user-confirmed vendor-cloud override markers."""
import argparse
import json
from pathlib import Path
import sqlite3

BLINK_NOTE_PREFIX="User-confirmed Blink mapping:"
BLINK_CAPABILITY="camera.provider.blink"
CAMERA_CAPABILITY="camera.video"
ALLOWED_DEVICE_TYPES={"network_camera","video_doorbell"}

def build_plan(connection):
    rows=connection.execute(
        """SELECT o.device_id,o.name,o.category,o.device_type,o.capabilities_json,o.note,
                  d.record_json
           FROM device_overrides AS o
           LEFT JOIN devices AS d ON d.id=o.device_id
           ORDER BY o.device_id"""
    ).fetchall()
    candidates=[]; blocked=[]
    for row in rows:
        device_id,name,category,device_type,caps_json,note,record_json=row
        if not str(note or "").startswith(BLINK_NOTE_PREFIX):
            continue
        try:
            capabilities=set(json.loads(caps_json or "[]"))
        except Exception:
            blocked.append({"device_id":device_id,"reason":"invalid_capabilities_json"}); continue
        if BLINK_CAPABILITY in capabilities:
            continue
        if CAMERA_CAPABILITY not in capabilities:
            blocked.append({"device_id":device_id,"reason":"missing_camera_video_capability"}); continue
        if device_type not in ALLOWED_DEVICE_TYPES:
            blocked.append({"device_id":device_id,"reason":"unexpected_device_type","device_type":device_type}); continue
        if record_json is None:
            blocked.append({"device_id":device_id,"reason":"missing_device_record"}); continue
        try:
            record=json.loads(record_json)
        except Exception:
            blocked.append({"device_id":device_id,"reason":"invalid_device_record_json"}); continue
        vendor=str(record.get("vendor") or "").strip().lower()
        metadata_note=str((record.get("metadata") or {}).get("override",{}).get("note") or "")
        if "amazon technologies" not in vendor:
            blocked.append({"device_id":device_id,"reason":"unexpected_vendor","vendor":record.get("vendor")}); continue
        if metadata_note != note:
            blocked.append({"device_id":device_id,"reason":"override_note_not_reflected_in_device_record"}); continue
        candidates.append({
            "device_id":device_id,"provider_id":"blink","note":note,
            "before_capabilities":sorted(capabilities),
            "after_capabilities":sorted(capabilities|{BLINK_CAPABILITY}),
            "device_type":device_type,"vendor":record.get("vendor"),
        })
    return {
        "format_version":1,"read_only":True,
        "candidate_count":len(candidates),"blocked_count":len(blocked),
        "candidates":candidates,"blocked":blocked,
        "requirements_before_apply":[
            "Stop the discovery service before applying so the in-memory registry cannot diverge.",
            "Regenerate this plan against the frozen database immediately before apply.",
            "Only legacy notes beginning with the exact user-confirmed Blink mapping prefix are eligible.",
            "Preserve every existing override field and capability while adding camera.provider.blink.",
        ],
    }

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("database",type=Path); args=ap.parse_args()
    uri=args.database.resolve().as_uri()+"?mode=ro"
    with sqlite3.connect(uri,uri=True) as c:
        c.execute("PRAGMA query_only=ON"); c.execute("BEGIN")
        print(json.dumps(build_plan(c),indent=2,sort_keys=True))
if __name__=="__main__": main()
