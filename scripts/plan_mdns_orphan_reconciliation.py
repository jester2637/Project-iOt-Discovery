#!/usr/bin/env python3
"""Read-only planner for reconciling weak mDNS-only records to strong device anchors."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sqlite3


MIGRATABLE_TABLES = {"observations", "identity_keys", "observation_daily_summaries"}


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def service_keys(record):
    keys=set()
    for service in record.get("services") or []:
        service_type=str(service.get("service_type") or "").strip().lower()
        name=str(service.get("name") or "").strip().rstrip(".").lower()
        host=str(service.get("host") or "").strip().rstrip(".").lower()
        if service_type.endswith(".local.") and name and host:
            keys.add(f"mdns:{service_type}|{name}|{host}")
    return keys


def strong_identity(record):
    return bool(record.get("mac_addresses") or record.get("ble_addresses") or record.get("service_ids"))


def covered_by_anchor(candidate, anchor):
    if not set(candidate.get("names") or []).issubset(set(anchor.get("names") or [])):
        return False
    if not set(candidate.get("ip_addresses") or []).issubset(set(anchor.get("ip_addresses") or [])):
        return False
    if not set(candidate.get("capabilities") or []).issubset(set(anchor.get("capabilities") or [])):
        return False
    if not service_keys(candidate).issubset(service_keys(anchor)):
        return False
    for field in ("vendor","model","device_type"):
        value=candidate.get(field)
        if value and anchor.get(field) and value != anchor.get(field):
            return False
    return True


def build_plan(connection):
    records={}
    created={}
    for device_id, created_at, raw in connection.execute("SELECT id, created_at, record_json FROM devices"):
        record=json.loads(raw)
        if record.get("id") != device_id:
            raise ValueError("Device ID differs from serialized record")
        records[device_id]=record
        created[device_id]=created_at

    strong_by_key=defaultdict(set)
    for device_id, record in records.items():
        if strong_identity(record):
            for key in service_keys(record):
                strong_by_key[key].add(device_id)

    candidates={}
    for device_id, record in records.items():
        if record.get("sources") != ["mdns"] or strong_identity(record):
            continue
        keys=service_keys(record)
        if not keys:
            continue
        anchors=set()
        for key in keys:
            anchors.update(strong_by_key.get(key,set()))
        candidates[device_id]=(record,keys,anchors)

    protected=defaultdict(set)
    history=defaultdict(lambda:defaultdict(int))
    tables=[row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    candidate_ids=set(candidates)
    for table in MIGRATABLE_TABLES:
        if table in tables:
            for device_id,count in connection.execute(
                f"SELECT device_id, COUNT(*) FROM {quote(table)} GROUP BY device_id"
            ):
                if device_id in candidate_ids:
                    history[device_id][table]=count

    pattern=re.compile("|".join(re.escape(v) for v in sorted(candidate_ids))) if candidate_ids else None
    if pattern:
        for table in tables:
            if table in {"devices","sqlite_sequence",*MIGRATABLE_TABLES}:
                continue
            for row in connection.execute(f"SELECT * FROM {quote(table)}"):
                for value in row:
                    if isinstance(value,str):
                        for match in pattern.finditer(value):
                            protected[match.group()].add(table)

    mappings=[]
    for candidate_id,(candidate,keys,anchors) in sorted(candidates.items(), key=lambda item: created[item[0]]):
        status="unmatched_no_strong_anchor"
        anchor_id=None
        reasons=[]
        if len(anchors)>1:
            status="blocked_multiple_strong_anchors"
        elif len(anchors)==1:
            anchor_id=next(iter(anchors))
            anchor=records[anchor_id]
            candidate_ips=set(candidate.get("ip_addresses") or [])
            anchor_ips=set(anchor.get("ip_addresses") or [])
            if not candidate_ips or not candidate_ips.intersection(anchor_ips):
                status="blocked_no_ip_corroboration"
            elif not covered_by_anchor(candidate,anchor):
                status="blocked_candidate_payload_not_covered"
            elif protected[candidate_id]:
                status="blocked_protected_references"
            else:
                status="candidate_requires_offline_review"
        mappings.append({
            "candidate_id":candidate_id,
            "anchor_id":anchor_id,
            "status":status,
            "service_keys":sorted(keys),
            "candidate_ips":sorted(candidate.get("ip_addresses") or []),
            "anchor_ips":sorted(records[anchor_id].get("ip_addresses") or []) if anchor_id else [],
            "anchor_mac_addresses":sorted(records[anchor_id].get("mac_addresses") or []) if anchor_id else [],
            "anchor_service_ids":sorted(records[anchor_id].get("service_ids") or []) if anchor_id else [],
            "protected_references":sorted(protected[candidate_id]),
            "history_rows_to_preserve":dict(history[candidate_id]),
        })

    redirects={
        item["candidate_id"]:item["anchor_id"]
        for item in mappings if item["status"]=="candidate_requires_offline_review"
    }
    return {
        "format_version":1,
        "read_only":True,
        "device_count":len(records),
        "candidate_count":len(mappings),
        "redirect_count":len(redirects),
        "redirects":redirects,
        "requirements_before_apply":[
            "Stop the discovery service and take a fresh verified backup.",
            "Rebuild this plan against the frozen production database immediately before apply.",
            "Preserve raw observations, identity-key time ranges, and daily-summary totals.",
            "Reject any candidate with protected control, override, live-state, or embedded references.",
        ],
        "mappings":mappings,
    }


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database",type=Path)
    args=parser.parse_args()
    uri=args.database.resolve().as_uri()+"?mode=ro"
    with sqlite3.connect(uri,uri=True) as connection:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        print(json.dumps(build_plan(connection),indent=2,sort_keys=True))


if __name__=="__main__":
    main()
