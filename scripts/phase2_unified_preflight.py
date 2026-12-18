#!/usr/bin/env python3
"""Offline/read-only deployment preflight for the unified inventory API.

Compares the UI projection's physical-device match count to the separately
validated Phase 2 exact-MAC crosswalk before production activation. Uses
only current Project IoT device records and HA's device/entity registries.
No service restart, network call, database mutation or private output.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from phase2_ha_crosswalk import crosswalk, load_project_devices
from iot_discovery.unified_inventory import build_unified_inventory, read_ha_registries


def preflight(project_db: Path, storage: Path) -> dict:
    records = load_project_devices(project_db)
    ha_devices, entities = read_ha_registries(storage)
    expected = crosswalk(records, ha_devices, entities)["summary"]
    actual = build_unified_inventory(records, ha_devices, entities)["counts"]
    checks = {
        "confirmed_equal": actual["confirmed"] == expected["confirmed_matches"],
        "ha_count_equal": actual["ha_devices"] == expected["home_assistant_devices"],
        "project_count_equal": actual["project_devices"] == expected["project_devices"],
        "ha_entities_equal": actual["ha_entities"] == expected["home_assistant_entities"],
        "ambiguous_equal": actual["ambiguous"] == expected["ambiguous_ha_devices"],
        "unmatched_equal": actual["ha_mac_unmatched"] == expected["ha_mac_without_project_match"],
        "missing_mac_equal": actual["ha_without_mac"] == expected["ha_without_valid_mac"],
    }
    result = {
        "read_only": True,
        "ready_for_authorized_activation": all(checks.values()),
        "checks": checks,
        "counts": actual,
        "ha_credentials_read": False,
        "device_commands_sent": 0,
        "registry_mutations": 0,
    }
    return result


def main() -> int:
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--project-db", type=Path, required=True)
    args.add_argument("--ha-storage", type=Path, required=True)
    chosen = args.parse_args()
    try:
        report = preflight(chosen.project_db, chosen.ha_storage)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print("Unified inventory preflight unavailable; no changes made.", file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True, indent=2))
    return 0 if report["ready_for_authorized_activation"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
