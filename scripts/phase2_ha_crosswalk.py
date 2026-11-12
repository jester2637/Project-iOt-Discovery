#!/usr/bin/env python3
"""Read-only, fail-closed crosswalk of Project IoT and Home Assistant identities.

Strong evidence only: an exact, syntactically valid 48-bit MAC in Project IoT's
current device record and HA's core.device_registry 'mac' connection. A match
is confirmed only when it is one-to-one across BOTH registries. Name, IP,
unique_id, device model, and non-MAC connections never establish identity.

Default stdout is aggregate-only. Optional details are written only on an
explicit --private-output path using exclusive create and 0600 permissions.
This script does NOT connect to Home Assistant APIs, send control commands,
mutate either registry, or infer physical device availability from HA entities.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any

_MAC_48 = re.compile(r"^(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}$|^[0-9a-fA-F]{12}$")
_PROJECT_ROOT = Path(__file__).resolve().parents[1]


def normalize_mac(value: object) -> str | None:
    if not isinstance(value, str) or not _MAC_48.fullmatch(value.strip()):
        return None
    text = re.sub(r"[:-]", "", value.strip()).lower()
    # No multicast/broadcast or zero-value MAC for physical identity.
    mac = bytes.fromhex(text)
    if mac == b"\x00" * 6 or mac == b"\xff" * 6 or (mac[0] & 1):
        return None
    return ":".join(text[i:i + 2] for i in range(0, 12, 2))


def load_project_devices(db_path: Path) -> list[dict[str, Any]]:
    path = db_path.expanduser().resolve(strict=True)
    if not path.is_file():
        raise ValueError("Project IoT database is not a regular file")
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=8)
    try:
        db.execute("PRAGMA query_only=ON")
        rows = db.execute("SELECT record_json FROM devices ORDER BY id").fetchall()
        items = [json.loads(row[0]) for row in rows]
        if any(not isinstance(d, dict) or not isinstance(d.get("id"), str) for d in items):
            raise ValueError("Invalid Project IoT device record")
        if len({d["id"] for d in items}) != len(items):
            raise ValueError("Duplicate Project IoT device ID")
        return items
    finally:
        db.close()


def _load_ha_items(storage: Path, filename: str, field: str) -> list[dict[str, Any]]:
    path = (storage / filename).resolve(strict=True)
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data.get("data", {}).get(field)
    if not isinstance(items, list) or any(not isinstance(x, dict) for x in items):
        raise ValueError(f"Invalid HA {filename} registry structure")
    return items


def _ha_macs(device: dict[str, Any]) -> set[str]:
    macs = set()
    for pair in device.get("connections") or []:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            continue
        if pair[0] != "mac":
            continue
        mac = normalize_mac(pair[1])
        if mac is not None:
            macs.add(mac)
    return macs


def crosswalk(
    project_devices: list[dict[str, Any]],
    ha_devices: list[dict[str, Any]],
    ha_entities: list[dict[str, Any]],
) -> dict[str, Any]:
    project_by_id: dict[str, dict[str, Any]] = {}
    ha_by_id: dict[str, dict[str, Any]] = {}
    project_macs: dict[str, set[str]] = {}
    ha_macs: dict[str, set[str]] = {}
    mac_to_project: dict[str, set[str]] = collections.defaultdict(set)

    for record in project_devices:
        key = record.get("id")
        if not isinstance(key, str) or not key or key in project_by_id:
            raise ValueError("Missing or duplicate Project IoT device ID")
        project_by_id[key] = record
        macs = {normalized for raw in (record.get("mac_addresses") or [])
                if (normalized := normalize_mac(raw)) is not None}
        project_macs[key] = macs
        for mac in macs:
            mac_to_project[mac].add(key)
    for record in ha_devices:
        key = record.get("id")
        if not isinstance(key, str) or not key or key in ha_by_id:
            raise ValueError("Missing or duplicate Home Assistant device ID")
        ha_by_id[key] = record
        ha_macs[key] = _ha_macs(record)

    candidates: dict[str, set[str]] = {}
    for key, macs in ha_macs.items():
        candidates[key] = set().union(*(mac_to_project.get(mac, set()) for mac in macs))
    project_claimed_by_ha: dict[str, set[str]] = collections.defaultdict(set)
    for ha_id, project_ids in candidates.items():
        for project_id in project_ids:
            project_claimed_by_ha[project_id].add(ha_id)

    entity_index: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    unbound_entities = 0
    for entity in ha_entities:
        ha_id = entity.get("device_id")
        if not ha_id:
            unbound_entities += 1
        elif ha_id in ha_by_id:
            entity_index[ha_id].append(entity)
        else:
            # Referenced registry device is missing: report without guessing.
            unbound_entities += 1

    detailed = []
    confirmed = 0
    conflict = 0
    ha_mac_no_match = 0
    ha_no_mac = 0
    matched_project_ids = set()
    matched_platforms = collections.Counter()
    matched_devices_by_platform = collections.Counter()
    for ha_id in sorted(ha_by_id):
        ha = ha_by_id[ha_id]
        possible = candidates[ha_id]
        macs = ha_macs[ha_id]
        if not macs:
            status = "ha_missing_mac"
            ha_no_mac += 1
        elif not possible:
            status = "ha_mac_no_project_match"
            ha_mac_no_match += 1
        elif len(possible) > 1:
            status = "ambiguous_multiple_project_devices"
            conflict += 1
        elif len(project_claimed_by_ha[next(iter(possible))]) > 1:
            status = "ambiguous_multiple_ha_devices"
            conflict += 1
        else:
            status = "confirmed_exact_mac_one_to_one"
            confirmed += 1
            project_id = next(iter(possible))
            matched_project_ids.add(project_id)
            confirmed_platforms = set()
            for entity in entity_index[ha_id]:
                if not entity.get("disabled_by"):
                    platform = str(entity.get("platform") or "unknown")
                    matched_platforms[platform] += 1
                    confirmed_platforms.add(platform)
            for platform in confirmed_platforms:
                matched_devices_by_platform[platform] += 1
        entries = entity_index[ha_id]
        detailed.append({
            "status": status,
            "ha_device_id": ha_id,
            "ha_name": ha.get("name_by_user") or ha.get("name"),
            "ha_disabled": bool(ha.get("disabled_by")),
            "ha_via_device_id": ha.get("via_device_id"),
            "ha_mac_connections": sorted(macs),
            "project_candidate_ids": sorted(possible),
            "project_names": {
                project_id: sorted(project_by_id[project_id].get("names") or [])
                for project_id in possible
            },
            "project_last_seen": {
                project_id: project_by_id[project_id].get("last_seen")
                for project_id in possible
            },
            "entity_ids": sorted(str(e["entity_id"]) for e in entries
                                 if isinstance(e.get("entity_id"), str)),
            "enabled_entity_ids": sorted(str(e["entity_id"]) for e in entries
                                         if isinstance(e.get("entity_id"), str)
                                         and not e.get("disabled_by")),
            "entity_platforms": dict(sorted(collections.Counter(
                str(e.get("platform") or "unknown") for e in entries
            ).items())),
        })

    status_counts = collections.Counter(item["status"] for item in detailed)
    confirmed_ha_ids = {
        item["ha_device_id"] for item in detailed
        if item["status"] == "confirmed_exact_mac_one_to_one"
    }
    related_children = 0
    for item in detailed:
        parent = item["ha_via_device_id"]
        # HA's own explicit parent/child graph is useful context, but does NOT
        # prove that the child has the same physical identity as the parent.
        related = bool(parent and parent in confirmed_ha_ids)
        item["via_confirmed_ha_parent"] = related
        if related:
            related_children += 1
    no_mac_by_entity_platform = collections.Counter()
    for item in detailed:
        if item["status"] != "ha_missing_mac":
            continue
        platforms = set(item["entity_platforms"]) or {"(no_entities)"}
        for platform in platforms:
            no_mac_by_entity_platform[platform] += 1
    summary = {
        "read_only": True,
        "matching_policy": "full_mac_48bit_unique_in_both_registries; no_name_or_ip_fallback",
        "project_devices": len(project_devices),
        "project_devices_with_valid_mac": sum(bool(x) for x in project_macs.values()),
        "home_assistant_devices": len(ha_devices),
        "home_assistant_devices_with_valid_mac": sum(bool(x) for x in ha_macs.values()),
        "home_assistant_entities": len(ha_entities),
        "ha_entities_unbound_or_orphaned": unbound_entities,
        "confirmed_matches": confirmed,
        "ambiguous_ha_devices": conflict,
        "ha_mac_without_project_match": ha_mac_no_match,
        "ha_without_valid_mac": ha_no_mac,
        "ha_without_valid_mac_by_entity_platform": dict(
            sorted(no_mac_by_entity_platform.items())
        ),
        "project_devices_without_confirmed_ha_match": len(project_devices) - len(matched_project_ids),
        "project_mac_collisions": sum(1 for owners in mac_to_project.values() if len(owners) > 1),
        "ha_child_records_linked_via_confirmed_parent": related_children,
        "confirmed_ha_entity_platforms": dict(sorted(matched_platforms.items())),
        "confirmed_ha_devices_by_platform": dict(sorted(matched_devices_by_platform.items())),
        "ha_status_counts": dict(sorted(status_counts.items())),
        "physical_controls_exercised": 0,
        "registries_mutated": False,
    }
    if confirmed + conflict + ha_mac_no_match + ha_no_mac != len(ha_devices):
        raise ValueError("Crosswalk classification invariant violated")
    return {"summary": summary, "devices": detailed}


def write_private_report(path: Path, result: dict[str, Any]) -> None:
    destination = path.expanduser()
    if not destination.is_absolute():
        raise ValueError("Private output must be an absolute path")
    if destination.exists():
        raise FileExistsError("Refusing to overwrite a private report")
    parent = destination.parent.resolve(strict=True)
    if not parent.is_dir():
        raise ValueError("Private report parent must be an existing directory")
    if parent == _PROJECT_ROOT or _PROJECT_ROOT in parent.parents:
        raise ValueError("Private report must be outside the Git repository")
    # Do not accidentally save a private household inventory in a different
    # repository/worktree (such as the running core or HA deployment repo).
    if any((folder / ".git").exists() for folder in (parent, *parent.parents)):
        raise ValueError("Private report cannot be placed in any Git checkout")
    dest = parent / destination.name
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(dest, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump({
                "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                **result,
            }, fp, indent=2, sort_keys=True)
            fp.write("\n")
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


def run(project_db: Path, ha_storage: Path) -> dict[str, Any]:
    project = load_project_devices(project_db)
    ha_devices = _load_ha_items(ha_storage, "core.device_registry", "devices")
    ha_entities = _load_ha_items(ha_storage, "core.entity_registry", "entities")
    return crosswalk(project, ha_devices, ha_entities)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-db", type=Path, required=True)
    parser.add_argument("--ha-storage", type=Path, required=True)
    parser.add_argument("--private-output", type=Path,
                        help="Private detailed crosswalk JSON: exclusive create, mode 0600")
    args = parser.parse_args()
    try:
        result = run(args.project_db, args.ha_storage)
        if args.private_output:
            write_private_report(args.private_output, result)
        print(json.dumps(result["summary"], indent=2, sort_keys=True))
        return 0
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, json.JSONDecodeError) as exc:
        print(f"Phase 2 read-only inventory failed: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
