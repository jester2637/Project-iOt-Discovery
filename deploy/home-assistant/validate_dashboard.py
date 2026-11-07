#!/usr/bin/env python3
"""Read-only validation of the Project IoT room dashboard and HomeKit allowlist.

Run with the existing Project IoT venv, which already provides PyYAML:
  /home/iotuser/project-iot-discovery/.venv/bin/python deploy/home-assistant/validate_dashboard.py
No Home Assistant admin token or Docker privileges needed.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
DASH = ROOT / "project-iot-dashboard.yaml"
INSTALLED = ROOT / "config" / "configuration.yaml"
REGISTRY = ROOT / "config" / ".storage" / "core.entity_registry"


def run() -> int:
    dashboard = yaml.safe_load(DASH.read_text())
    if not isinstance(dashboard.get("views"), list):
        raise ValueError("Dashboard has no views")
    if len(dashboard["views"]) < 3:
        raise ValueError("Expected multiple room views")
    config = yaml.safe_load(INSTALLED.read_text())
    bridges = config.get("homekit", [])
    assert len(bridges) == 1, "HomeKit bridge changed unexpectedly"
    allowlist = bridges[0]["filter"].get("include_entities", [])
    expected = {"input_boolean.project_iot_bridge_test", "switch.office_office"}
    assert set(allowlist) == expected, f"Unreviewed HomeKit exposure: {allowlist}"
    assert "switch.office_conners_room" not in allowlist, "SmartThings Office must not be exported"
    lovelace = config.get("lovelace", {})
    registration = lovelace.get("dashboards", {}).get("project-iot")
    if registration is not None:
        assert registration.get("mode") == "yaml"
        assert registration.get("filename") == DASH.name

    entities = {
        e["entity_id"]
        for e in json.loads(REGISTRY.read_text())["data"]["entities"]
        if not e.get("disabled_by")
    }
    referenced: list[str] = []
    paths: list[str] = []

    def walk(node: object):
        if isinstance(node, dict):
            if node.get("type") in ("tile", "entities") and isinstance(node.get("entity"), str):
                referenced.append(node["entity"])
            for val in node.values():
                walk(val)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for view in dashboard["views"]:
        paths.append(view["path"])
        walk(view.get("cards", []))
    assert len(paths) == len(set(paths)), "Duplicate dashboard path"
    missing = sorted(set(referenced) - entities - {"input_boolean.project_iot_bridge_test"})
    if missing:
        raise ValueError("Missing or disabled entity: " + ", ".join(missing))
    if "switch.office_conners_room" in referenced:
        raise ValueError("Duplicate legacy Office entity in dashboard")
    print(f"PASS: {len(paths)} dashboard views; {len(set(referenced))} known entity IDs")
    print("PASS: only virtual switch and native Office exposed to HomeKit")
    print("PASS: no unrecognized or disabled dashboard entity IDs")
    print("Platforms: other household devices may still use SmartThings until individually migrated")
    if registration is None:
        print("INFO: dashboard still staged; no lovelace registration in live config yet")
    else:
        print("PASS: dashboard registered separately from existing Overview")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(run())
    except (AssertionError, ValueError, OSError, yaml.YAMLError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        raise SystemExit(1)
