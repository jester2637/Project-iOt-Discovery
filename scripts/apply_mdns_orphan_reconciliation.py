#!/usr/bin/env python3
"""Offline transactional application of a reviewed weak-mDNS reconciliation plan."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sqlite3

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location("mdns_orphan_plan",HERE/"plan_mdns_orphan_reconciliation.py")
planner=importlib.util.module_from_spec(spec); spec.loader.exec_module(planner)


def load_plan(path):
    data=json.loads(Path(path).read_text())
    if data.get("format_version") != 1 or not data.get("read_only"):
        raise ValueError("Unsupported reconciliation plan")
    return data


def normalized_plan(plan):
    return {k:v for k,v in plan.items() if k != "requirements_before_apply"}


def refuse_if_database_open_by_other_process(database):
    target=database.resolve()
    me=os.getpid()
    proc=Path("/proc")
    if not proc.exists():
        return
    for entry in proc.iterdir():
        if not entry.name.isdigit() or int(entry.name)==me:
            continue
        try:
            links=list((entry/"fd").iterdir())
        except (PermissionError,FileNotFoundError,ProcessLookupError):
            continue
        for link in links:
            try:
                opened=link.resolve()
            except (PermissionError,FileNotFoundError,ProcessLookupError,OSError):
                continue
            if opened == target:
                raise RuntimeError(f"Database is open by process {entry.name}; stop the service before apply")


def apply(connection, reviewed):
    current=planner.build_plan(connection)
    if normalized_plan(current) != normalized_plan(reviewed):
        raise RuntimeError("Current database no longer matches reviewed reconciliation plan")
    redirects=dict(reviewed.get("redirects") or {})
    if len(redirects) != int(reviewed.get("redirect_count",0)):
        raise RuntimeError("Redirect count mismatch")
    if not redirects:
        return {"redirects_applied":0,"devices_deleted":0,"observations_moved":0,
                "identity_keys_coalesced":0,"summaries_coalesced":0}

    allowed={
        item["candidate_id"]
        for item in reviewed["mappings"]
        if item["status"]=="candidate_requires_offline_review"
    }
    if set(redirects) != allowed:
        raise RuntimeError("Redirect set differs from reviewed candidates")

    obs_before=connection.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
    identity_before=connection.execute("SELECT COUNT(*) FROM identity_keys").fetchone()[0]
    device_before=connection.execute("SELECT COUNT(*) FROM devices").fetchone()[0]
    summary_total_before=connection.execute(
        "SELECT COALESCE(SUM(observation_count),0) FROM observation_daily_summaries"
    ).fetchone()[0]
    audit_before=connection.execute("SELECT COUNT(*) FROM control_audit").fetchone()[0] if connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='control_audit'"
    ).fetchone() else None

    observations_moved=0
    identity_keys_coalesced=0
    summaries_coalesced=0
    connection.execute("BEGIN IMMEDIATE")
    try:
        for old,anchor in redirects.items():
            observations_moved += connection.execute(
                "SELECT COUNT(*) FROM observations WHERE device_id=?",(old,)
            ).fetchone()[0]
            connection.execute("UPDATE observations SET device_id=? WHERE device_id=?",(anchor,old))

            rows=connection.execute(
                "SELECT identity_key,kind,first_seen,last_seen FROM identity_keys WHERE device_id=?",(old,)
            ).fetchall()
            for key,kind,first,last in rows:
                existing=connection.execute(
                    "SELECT kind,first_seen,last_seen FROM identity_keys WHERE identity_key=? AND device_id=?",
                    (key,anchor),
                ).fetchone()
                if existing:
                    if existing[0] != kind:
                        raise RuntimeError("Identity-key kind collision")
                    connection.execute(
                        "UPDATE identity_keys SET first_seen=min(first_seen,?),last_seen=max(last_seen,?) "
                        "WHERE identity_key=? AND device_id=?",(first,last,key,anchor)
                    )
                    connection.execute(
                        "DELETE FROM identity_keys WHERE identity_key=? AND device_id=?",(key,old)
                    )
                    identity_keys_coalesced += 1
                else:
                    connection.execute(
                        "UPDATE identity_keys SET device_id=? WHERE identity_key=? AND device_id=?",
                        (anchor,key,old),
                    )

            rows=connection.execute(
                "SELECT day,source,observation_count,first_seen,last_seen "
                "FROM observation_daily_summaries WHERE device_id=?",(old,)
            ).fetchall()
            for day,source,count,first,last in rows:
                existing=connection.execute(
                    "SELECT observation_count FROM observation_daily_summaries "
                    "WHERE day=? AND device_id=? AND source=?",(day,anchor,source)
                ).fetchone()
                if existing:
                    connection.execute(
                        "UPDATE observation_daily_summaries SET observation_count=observation_count+?,"
                        "first_seen=min(first_seen,?),last_seen=max(last_seen,?) "
                        "WHERE day=? AND device_id=? AND source=?",
                        (count,first,last,day,anchor,source),
                    )
                    connection.execute(
                        "DELETE FROM observation_daily_summaries WHERE day=? AND device_id=? AND source=?",
                        (day,old,source),
                    )
                    summaries_coalesced += 1
                else:
                    connection.execute(
                        "UPDATE observation_daily_summaries SET device_id=? "
                        "WHERE day=? AND device_id=? AND source=?",(anchor,day,old,source)
                    )

            connection.execute("DELETE FROM devices WHERE id=?",(old,))

        fk=list(connection.execute("PRAGMA foreign_key_check"))
        if fk:
            raise RuntimeError(f"Foreign-key check failed: {fk[:3]}")
        if connection.execute("SELECT COUNT(*) FROM observations").fetchone()[0] != obs_before:
            raise RuntimeError("Observation count changed")
        if connection.execute("SELECT COUNT(*) FROM devices").fetchone()[0] != device_before-len(redirects):
            raise RuntimeError("Unexpected device count after reconciliation")
        if connection.execute(
            "SELECT COALESCE(SUM(observation_count),0) FROM observation_daily_summaries"
        ).fetchone()[0] != summary_total_before:
            raise RuntimeError("Daily-summary observation total changed")
        if connection.execute("SELECT COUNT(*) FROM identity_keys").fetchone()[0] != identity_before-identity_keys_coalesced:
            raise RuntimeError("Unexpected identity-key count after coalescing")
        if audit_before is not None and connection.execute("SELECT COUNT(*) FROM control_audit").fetchone()[0] != audit_before:
            raise RuntimeError("Control-audit count changed")
        for old in redirects:
            for table in ("devices","observations","identity_keys","observation_daily_summaries"):
                column="id" if table=="devices" else "device_id"
                if connection.execute(f"SELECT 1 FROM {table} WHERE {column}=? LIMIT 1",(old,)).fetchone():
                    raise RuntimeError(f"Redirect source remains in {table}")
        connection.commit()
    except Exception:
        connection.rollback()
        raise

    return {
        "redirects_applied":len(redirects),
        "devices_deleted":len(redirects),
        "observations_moved":observations_moved,
        "identity_keys_coalesced":identity_keys_coalesced,
        "summaries_coalesced":summaries_coalesced,
    }


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("database",type=Path)
    ap.add_argument("reviewed_plan",type=Path)
    ap.add_argument("--apply",action="store_true",help="Required explicit offline mutation flag")
    args=ap.parse_args()
    if not args.apply:
        raise SystemExit("Refusing to modify database without --apply")
    reviewed=load_plan(args.reviewed_plan)
    refuse_if_database_open_by_other_process(args.database)
    with sqlite3.connect(args.database) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        print(json.dumps(apply(connection,reviewed),sort_keys=True))


if __name__=="__main__":
    main()
