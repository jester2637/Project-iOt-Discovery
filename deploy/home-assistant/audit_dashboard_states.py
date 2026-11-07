#!/usr/bin/env python3
"""Read-only state availability audit for installed Project IoT HA dashboard.

Does not invoke service calls, modify HA state, or require auth tokens.
Queries the existing Home Assistant recorder database in read-only mode.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent
dashboard = yaml.safe_load((ROOT / "config/project-iot-dashboard.yaml").read_text())
entities: set[str] = set()


def collect(node: object) -> None:
    if isinstance(node, dict):
        if node.get("type") == "tile" and isinstance(node.get("entity"), str):
            entities.add(node["entity"])
        for child in node.values():
            collect(child)
    elif isinstance(node, list):
        for child in node:
            collect(child)


collect(dashboard)
db_file = ROOT / "config/home-assistant_v2.db"
if not db_file.exists():
    print("No HA recorder database: unable to audit current states", file=sys.stderr)
    sys.exit(2)

con = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=10)
try:
    con.execute("PRAGMA query_only = ON")
    sql = """
        SELECT sm.entity_id, s.state, s.last_updated_ts
        FROM states_meta sm
        LEFT JOIN states s ON s.state_id = (
            SELECT MAX(s2.state_id)
            FROM states s2
            WHERE s2.metadata_id = sm.metadata_id
        )
        WHERE sm.entity_id IN (""" + ",".join("?" for _ in entities) + ")"
    states = {eid: (state, updated) for eid, state, updated in con.execute(sql, sorted(entities))}
finally:
    con.close()

unavailable = []
for eid in sorted(entities):
    val = states.get(eid)
    if val is None or val[0] in (None, "unknown", "unavailable"):
        unavailable.append(eid)
        print(f"UNAVAILABLE: {eid} ({val[0] if val else 'no recorder state'})")

print(f"Dashboard tiles with entities: {len(entities)}")
print(f"Available/readable: {len(entities) - len(unavailable)}")
print(f"Unavailable/unknown/no-state: {len(unavailable)}")
print("NOTE: recorder shows latest stored state, not a guaranteed instantaneous live reading.")
# Informative report; unavailable devices should not block deployments.
sys.exit(0)
