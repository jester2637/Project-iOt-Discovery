#!/usr/bin/env python3
"""Stage only the three user-verified native TP-Link dimmers in the paired HomeKit Bridge.

No elevated access, Home Assistant restart, device commands, or registry writes.
Refuses to overwrite unrecognized HA configurations. Run with the existing
Project IoT virtualenv on the Raspberry Pi after pulling the Git branch.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
LIVE = ROOT / "config/configuration.yaml"
EXAMPLE = ROOT / "configuration.yaml.example"
REGISTRY = ROOT / "config/.storage/core.entity_registry"
BACKUP = ROOT / "config/configuration.yaml.pre-three-dimmers-20261107.bak"

PREVIOUS = {"input_boolean.project_iot_bridge_test", "switch.office_office"}
APPROVED = PREVIOUS | {
    "light.master_bedroom_master_bedroom_spotlight_dimmer",
    "light.stairs_stairs_2",
    "light.hallway_upstairs_hallway_lights_2",
}
EXPOSED = APPROVED - {"input_boolean.project_iot_bridge_test"}


def fail(msg: str) -> None:
    raise ValueError(msg)


def only_other_config(cfg: dict) -> dict:
    c = copy.deepcopy(cfg)
    c.pop("homekit", None)
    return c


def bridge(cfg: dict) -> dict:
    b = cfg.get("homekit", [])
    if not isinstance(b, list) or len(b) != 1:
        fail("One and only one existing HomeKit Bridge is required")
    obj = b[0]
    if obj.get("name") != "Project IoT Bridge" or obj.get("port") != 21063:
        fail("Paired HomeKit bridge identity must stay unchanged")
    return obj


def main() -> None:
    live_bytes = LIVE.read_bytes()
    current = yaml.safe_load(live_bytes)
    desired = yaml.safe_load(EXAMPLE.read_bytes())
    if not isinstance(current, dict) or not isinstance(desired, dict):
        fail("Configuration must be a mapping")
    if only_other_config(current) != only_other_config(desired):
        fail("Existing config differs from template beyond the approved HomeKit change")
    existing_bridge = bridge(current)
    desired_bridge = bridge(desired)
    target_list = desired_bridge.get("filter", {}).get("include_entities", [])
    if len(target_list) != len(APPROVED) or set(target_list) != APPROVED:
        fail("Template exposes unexpected entities")
    if set(desired_bridge.get("entity_config", {})) != EXPOSED:
        fail("Template HomeKit metadata is unexpected")
    if set(target_list) != {
        "input_boolean.project_iot_bridge_test",
        "switch.office_office",
        "light.master_bedroom_master_bedroom_spotlight_dimmer",
        "light.stairs_stairs_2",
        "light.hallway_upstairs_hallway_lights_2",
    }:
        fail("Hard-coded approval scope changed")
    enabled = {
        x["entity_id"]: x for x in json.loads(REGISTRY.read_text())["data"]["entities"]
        if x.get("disabled_by") is None
    }
    for entity in sorted(EXPOSED):
        if entity not in enabled or enabled[entity].get("platform") != "tplink":
            fail(f"Not an enabled native TP-Link entity: {entity}")
    existing = existing_bridge.get("filter", {}).get("include_entities", [])
    if set(existing) == APPROVED and len(existing) == len(APPROVED):
        print("ALREADY STAGED: five-entity HomeKit allowlist; restart still required to load changes")
        return
    if len(existing) != len(PREVIOUS) or set(existing) != PREVIOUS:
        fail(f"Unexpected prior HomeKit allowlist; refusing change: {existing}")
    if set(existing_bridge.get("entity_config", {})) != {"switch.office_office"}:
        fail("Unexpected existing HomeKit entity_config")
    if BACKUP.exists():
        fail(f"Backup path already exists: {BACKUP}")
    if LIVE.stat().st_mode & 0o077:
        fail("Existing HA config has permissive file mode; refusing to stage")
    shutil.copy2(LIVE, BACKUP)
    tmpname = None
    try:
        with tempfile.NamedTemporaryFile("wb", prefix=".homekit-staged-", suffix=".yaml",
                                         dir=LIVE.parent, delete=False) as fp:
            tmpname = fp.name
            fp.write(EXAMPLE.read_bytes())
        os.chmod(tmpname, 0o600)
        os.replace(tmpname, LIVE)
    except BaseException:
        if tmpname and os.path.exists(tmpname):
            os.unlink(tmpname)
        raise
    print("STAGED: same paired HomeKit bridge, five approved entities only")
    print("BACKUP:", BACKUP)
    print("NO RESTART: existing Siri controls unaffected until owner restarts Home Assistant")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, yaml.YAMLError) as exc:
        print("REFUSED:", exc, file=sys.stderr)
        sys.exit(1)
