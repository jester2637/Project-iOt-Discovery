#!/usr/bin/env python3
"""Offline transactional application of a reviewed duplicate cleanup plan."""
import argparse, importlib.util, json, os, sqlite3, sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location("dupplan", HERE/"plan_duplicate_cleanup.py")
planner=importlib.util.module_from_spec(spec); spec.loader.exec_module(planner)

def load_plan(path):
    data=json.loads(Path(path).read_text())
    if data.get("format_version") != 1 or not data.get("read_only"):
        raise ValueError("Unsupported cleanup plan")
    return data

def normalized_plan(plan):
    return {k:v for k,v in plan.items() if k != "requirements_before_apply"}

def apply(connection, reviewed):
    current=planner.build_plan(connection)
    if normalized_plan(current) != normalized_plan(reviewed):
        raise RuntimeError("Current database no longer matches reviewed cleanup plan")
    redirects={}
    for group in reviewed["groups"]:
        if group["status"] != "candidate_requires_offline_review":
            raise RuntimeError("Reviewed plan contains a blocked group")
        redirects.update(group["proposed_redirects"])
    if len(redirects) != reviewed["candidate_redirect_count"]:
        raise RuntimeError("Redirect count mismatch")
    if not redirects:
        return {"redirects_applied":0,"observations_moved":0,"identity_keys_coalesced":0,"devices_deleted":0}

    obs_before=connection.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
    ids_before=connection.execute("SELECT COUNT(*) FROM identity_keys").fetchone()[0]
    devices_before=connection.execute("SELECT COUNT(*) FROM devices").fetchone()[0]
    observations_moved=0; identity_keys_coalesced=0

    connection.execute("BEGIN IMMEDIATE")
    try:
        for old, canonical in redirects.items():
            observations_moved += connection.execute(
                "SELECT COUNT(*) FROM observations WHERE device_id=?", (old,)
            ).fetchone()[0]
            connection.execute("UPDATE observations SET device_id=? WHERE device_id=?", (canonical,old))

            rows=connection.execute(
                "SELECT identity_key,kind,first_seen,last_seen FROM identity_keys WHERE device_id=?", (old,)
            ).fetchall()
            for key,kind,first,last in rows:
                existing=connection.execute(
                    "SELECT kind,first_seen,last_seen FROM identity_keys WHERE identity_key=? AND device_id=?",
                    (key,canonical),
                ).fetchone()
                if existing:
                    if existing[0] != kind:
                        raise RuntimeError("Identity-key kind collision")
                    connection.execute(
                        "UPDATE identity_keys SET first_seen=min(first_seen,?), last_seen=max(last_seen,?) "
                        "WHERE identity_key=? AND device_id=?",
                        (first,last,key,canonical),
                    )
                    connection.execute(
                        "DELETE FROM identity_keys WHERE identity_key=? AND device_id=?", (key,old)
                    )
                    identity_keys_coalesced += 1
                else:
                    connection.execute(
                        "UPDATE identity_keys SET device_id=? WHERE identity_key=? AND device_id=?",
                        (canonical,key,old),
                    )
            connection.execute("DELETE FROM devices WHERE id=?", (old,))

        fk=list(connection.execute("PRAGMA foreign_key_check"))
        if fk: raise RuntimeError(f"Foreign-key check failed: {fk[:3]}")
        if connection.execute("SELECT COUNT(*) FROM observations").fetchone()[0] != obs_before:
            raise RuntimeError("Observation count changed")
        if connection.execute("SELECT COUNT(*) FROM devices").fetchone()[0] != devices_before-len(redirects):
            raise RuntimeError("Unexpected device count after cleanup")
        ids_after=connection.execute("SELECT COUNT(*) FROM identity_keys").fetchone()[0]
        if ids_after != ids_before-identity_keys_coalesced:
            raise RuntimeError("Unexpected identity-key count after coalescing")
        for old in redirects:
            for table in ("devices","observations","identity_keys"):
                if connection.execute(f"SELECT 1 FROM {table} WHERE "+("id" if table=="devices" else "device_id")+"=? LIMIT 1",(old,)).fetchone():
                    raise RuntimeError(f"Redirect source remains in {table}")
        connection.commit()
    except Exception:
        connection.rollback(); raise
    return {"redirects_applied":len(redirects),"observations_moved":observations_moved,
            "identity_keys_coalesced":identity_keys_coalesced,"devices_deleted":len(redirects)}


def refuse_if_database_open_by_other_process(database):
    target=database.resolve()
    me=os.getpid()
    proc=Path("/proc")
    if not proc.exists():
        return
    for entry in proc.iterdir():
        if not entry.name.isdigit() or int(entry.name)==me:
            continue
        fd=entry/"fd"
        try:
            links=list(fd.iterdir())
        except (PermissionError,FileNotFoundError,ProcessLookupError):
            continue
        for link in links:
            try:
                opened=link.resolve()
            except (PermissionError,FileNotFoundError,ProcessLookupError,OSError):
                continue
            if opened == target:
                raise RuntimeError(f"Database is open by process {entry.name}; stop the service before apply")

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("database",type=Path); ap.add_argument("reviewed_plan",type=Path)
    ap.add_argument("--apply",action="store_true",help="Required explicit offline mutation flag")
    args=ap.parse_args()
    if not args.apply:
        raise SystemExit("Refusing to modify database without --apply")
    reviewed=load_plan(args.reviewed_plan)
    refuse_if_database_open_by_other_process(args.database)
    with sqlite3.connect(args.database) as c:
        c.execute("PRAGMA foreign_keys=ON")
        print(json.dumps(apply(c,reviewed),sort_keys=True))
if __name__=="__main__": main()
