#!/usr/bin/env python3
"""Read-only SmartThings identity review adapter. Never promotes names to identity.

SmartThings HA registry IDs are cloud IDs, not device MACs. Project IoT stores
authenticated Kasa aliases/MACs but no SmartThings UUIDs as of November 2026.
The adapter therefore prepares *unverified* owner-review suggestions only.
It never creates, merges, overrides, or links registry records.

Default stdout is aggregate-only. --private-output saves detailed device names,
UUIDs and candidate IDs exclusively in a 0600 file outside every Git checkout.
"""
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path
import re
import sqlite3
import sys
import unicodedata
import uuid
from typing import Any

from phase2_ha_crosswalk import (
    _load_ha_items,
    load_project_devices,
    normalize_mac,
    write_private_report,
)


def _vendor_id(record: dict[str, Any]) -> str | None:
    """Accept exactly one well-formed, canonical SmartThings UUID from HA IDs."""
    values = []
    for pair in record.get("identifiers") or []:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        if pair[0] != "smartthings" or not isinstance(pair[1], str):
            continue
        value = pair[1].strip().lower()
        try:
            canonical = str(uuid.UUID(value))
        except (ValueError, AttributeError):
            continue
        if canonical == value:
            values.append(canonical)
    return values[0] if len(set(values)) == 1 and len(values) == 1 else None


def _alias(value: object) -> str:
    if not isinstance(value, str):
        return ""
    normalized = unicodedata.normalize("NFKC", value).casefold().strip()
    # The alias is used for an ADVISORY suggestion only, never identity.
    return "".join(char for char in normalized if char.isalnum())


def _model(value: object) -> str:
    if not isinstance(value, str):
        return ""
    # Normalize only an optional market suffix, e.g. KS230(US) -> ks230.
    base = re.sub(r"\s*\([A-Za-z]{2,3}\)\s*$", "", value.strip())
    return _alias(base)


def smartthings_review(
    project_devices: list[dict[str, Any]],
    ha_devices: list[dict[str, Any]],
    ha_entities: list[dict[str, Any]],
) -> dict[str, Any]:
    project_by_id = {}
    pi_kasa = []
    for p in project_devices:
        pid = p.get("id")
        if not isinstance(pid, str) or not pid or pid in project_by_id:
            raise ValueError("Duplicate or invalid Project IoT device ID")
        project_by_id[pid] = p
        meta = p.get("metadata") or {}
        kasa = meta.get("kasa") if isinstance(meta, dict) else None
        if not isinstance(kasa, dict):
            continue
        authenticated_alias = kasa.get("authenticated_alias")
        valid_macs = sorted(set(filter(None, (normalize_mac(x) for x in (p.get("mac_addresses") or [])))))
        if not valid_macs or not _alias(authenticated_alias) or not _model(p.get("model")):
            continue
        pi_kasa.append({
            "id": pid, "authenticated_alias": authenticated_alias,
            "macs": valid_macs, "model": p.get("model"),
        })
    platform_by_device: dict[str, set[str]] = collections.defaultdict(set)
    for e in ha_entities:
        if e.get("device_id") and e.get("platform"):
            platform_by_device[str(e["device_id"])].add(str(e["platform"]))
    ha_by_id = {}
    st_records = []
    for h in ha_devices:
        hid = h.get("id")
        if not isinstance(hid, str) or not hid or hid in ha_by_id:
            raise ValueError("Duplicate or invalid Home Assistant device ID")
        ha_by_id[hid] = h
        if "smartthings" in platform_by_device.get(hid, set()):
            st_records.append(h)
    st_ids = [_vendor_id(h) for h in st_records]
    id_counts = collections.Counter(x for x in st_ids if x)
    pi_alias_index: dict[tuple[str, str], set[str]] = collections.defaultdict(set)
    for p in pi_kasa:
        pi_alias_index[(_alias(p["authenticated_alias"]), _model(p["model"]))].add(p["id"])

    entries = []
    review_claims: dict[str, set[str]] = collections.defaultdict(set)
    for h, vendor_id in sorted(zip(st_records, st_ids), key=lambda x: str(x[0]["id"])):
        hid = h["id"]
        candidate_ids = set()
        valid_vendor = bool(vendor_id and id_counts[vendor_id] == 1)
        # Strictly limit suggestions to SmartThings TP-LINK records; other
        # cloud providers use different/unknown identity mechanisms.
        if valid_vendor and h.get("manufacturer") == "TP-LINK":
            names = {_alias(x) for x in (h.get("name"), h.get("name_by_user"))}
            names.discard("")
            model = _model(h.get("model"))
            if model:
                for name in names:
                    candidate_ids.update(pi_alias_index.get((name, model), set()))
        for pid in candidate_ids:
            review_claims[pid].add(hid)
        entries.append({
            "ha_device_id": hid,
            "smartthings_device_id": vendor_id,
            "vendor_id_valid_unique": valid_vendor,
            "ha_name": h.get("name_by_user") or h.get("name"),
            "manufacturer": h.get("manufacturer"),
            "model": h.get("model"),
            "status": "pending",
            "review_candidate_project_ids": sorted(candidate_ids),
            "candidate_kasa_macs": {
                p["id"]: p["macs"] for p in pi_kasa if p["id"] in candidate_ids
            },
            "evidence": "exact_alias_plus_model_only; NOT proof of physical identity"
                if candidate_ids else "no_comparable_authenticated_local_alias_and_model",
        })
    for e in entries:
        candidates = e["review_candidate_project_ids"]
        if not e["vendor_id_valid_unique"]:
            e["status"] = "invalid_or_duplicate_smartthings_vendor_id"
            e["review_candidate_project_ids"] = []
            e["candidate_kasa_macs"] = {}
        elif len(candidates) == 1 and len(review_claims[candidates[0]]) == 1:
            e["status"] = "review_only_unique_alias_model"
        elif candidates:
            e["status"] = "ambiguous_review_candidate"
        else:
            e["status"] = "unresolved_no_shared_identity_evidence"
    status = collections.Counter(e["status"] for e in entries)
    summary = {
        "read_only": True,
        "smartthings_ha_devices": len(st_records),
        "smartthings_ha_entities": sum(e.get("platform") == "smartthings" for e in ha_entities),
        "unique_valid_smartthings_vendor_ids": sum(e["vendor_id_valid_unique"] for e in entries),
        "authenticated_project_iot_kasa_devices": len(pi_kasa),
        "review_only_unique_alias_model": status["review_only_unique_alias_model"],
        "ambiguous_review_candidates": status["ambiguous_review_candidate"],
        "unresolved_no_shared_identity_evidence": status["unresolved_no_shared_identity_evidence"],
        "invalid_or_duplicate_vendor_ids": status["invalid_or_duplicate_smartthings_vendor_id"],
        "confirmed_smartthings_to_project_iot_links": 0,
        "physical_devices_actuated": 0,
        "registry_mutations": 0,
        "matching_policy": "no_automatic_cloud_to_local_identity; aliases_and_models_review_only",
        "next_step": "Independently verify SmartThings UUID-to-local-MAC linkage before approval",
    }
    assert sum(status.values()) == len(entries)
    return {"summary": summary, "review_queue": entries}


def run(db_path: Path, ha_storage: Path) -> dict[str, Any]:
    return smartthings_review(
        load_project_devices(db_path),
        _load_ha_items(ha_storage, "core.device_registry", "devices"),
        _load_ha_items(ha_storage, "core.entity_registry", "entities"),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-db", type=Path, required=True)
    parser.add_argument("--ha-storage", type=Path, required=True)
    parser.add_argument("--private-output", type=Path,
                        help="Full review queue (sensitive); exclusive create mode 0600")
    args = parser.parse_args()
    try:
        result = run(args.project_db, args.ha_storage)
        if args.private_output:
            write_private_report(args.private_output, result)
        print(json.dumps(result["summary"], indent=2, sort_keys=True))
        return 0
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, json.JSONDecodeError) as exc:
        print(f"SmartThings review refused: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
