#!/usr/bin/env python3
"""Read-only validation of the Project IoT room dashboard and HomeKit allowlist.

Run with the existing Project IoT venv, which already provides PyYAML:
  /home/iotuser/project-iot-discovery/.venv/bin/python deploy/home-assistant/validate_dashboard.py
No Home Assistant admin token or Docker privileges needed.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml
from jinja2 import Environment, TemplateSyntaxError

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
    expected = {
        "input_boolean.project_iot_bridge_test",
        "switch.office_office",
        "light.master_bedroom_master_bedroom_spotlight_dimmer",
        "light.stairs_stairs_2",
        "light.hallway_upstairs_hallway_lights_2",
    }
    assert set(allowlist) == expected, f"Unreviewed HomeKit exposure: {allowlist}"
    assert "switch.office_conners_room" not in allowlist, "SmartThings Office must not be exported"
    assert len(allowlist) == len(expected), "Duplicate HomeKit entities"
    assert set(bridges[0].get("entity_config", {})) == expected - {
        "input_boolean.project_iot_bridge_test"
    }, "Unexpected HomeKit accessory metadata"
    lovelace = config.get("lovelace", {})
    registration = lovelace.get("dashboards", {}).get("project-iot")
    if registration is not None:
        assert registration.get("mode") == "yaml"
        assert registration.get("filename") == DASH.name

    registry = {
        e["entity_id"]: e
        for e in json.loads(REGISTRY.read_text())["data"]["entities"]
        if not e.get("disabled_by")
    }
    entities = set(registry)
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
    assert "system-status" in paths, "Read-only system status view is required"
    status = next(view for view in dashboard["views"] if view["path"] == "system-status")
    assert all(card.get("type") == "markdown" for card in status["cards"]), (
        "System status must remain read-only: markdown cards only"
    )
    assert len(status["cards"]) >= 3, "Missing local Kasa/motion/system status sections"
    status_text = "\n".join(card["content"] for card in status["cards"])
    # Jinja parser checks template syntax without executing HA actions.
    jinja = Environment()
    for card in status["cards"]:
        jinja.parse(card["content"])
        # Smoke-test rendered output with an isolated fake state provider;
        # this does not talk to HA or activate any physical devices.
        fake_output = jinja.from_string(card["content"]).render(
            states=lambda entity_id: "off"
        )
        assert "{{" not in fake_output and "{%" not in fake_output, (
            "Unrendered status template markers"
        )
        assert len(fake_output.strip()) > 20, "Empty rendered status section"
    motion_enable_states = {
        "switch.first_floor_half_bathroom_half_bathroom_motion_sensor",
        "switch.master_bedroom_master_closet_motion_sensor",
        "switch.master_bedroom_master_bathroom_motion_motion_sensor",
    }
    if not all(x in status_text for x in motion_enable_states):
        raise ValueError("System Status is missing a motion-enable readout")
    native_card = next(
        card for card in status["cards"]
        if "Native local Kasa" in card["content"]
    )
    all_up = jinja.from_string(native_card["content"]).render(
        states=lambda entity_id: "on"
    )
    one_down = jinja.from_string(native_card["content"]).render(
        states=lambda entity_id: "unavailable" if entity_id == "switch.office_office" else "off"
    )
    assert "19 / 19" in all_up, "All-native-up template count incorrect"
    assert "18 / 19" in one_down, "Native-degraded template count incorrect"
    print("PASS: read-only System Status view; Jinja syntax valid; 3 motion features only displayed")
    missing = sorted(set(referenced) - entities - {"input_boolean.project_iot_bridge_test"})
    if missing:
        raise ValueError("Missing or disabled entity: " + ", ".join(missing))
    if "switch.office_conners_room" in referenced:
        raise ValueError("Duplicate legacy Office entity in dashboard")
    # These primary loads are now represented by native TP-Link controls on regular
    # room/Quick views; SmartThings entries remain installed only as fallback.
    migrated = {
        "switch.living_room_above_coffee_bar_recessed": "switch.living_room_above_coffee_bar_recessed_2",
        "switch.living_room_coffee_bar_cabinets": "switch.living_room_coffee_bar_cabinets_2",
        "switch.hallway_first_floor_entryway_cutout": "switch.hallway_first_floor_entryway_cutout_2",
        "light.hallway_first_floor_front_door_dimmer": "light.hallway_first_floor_front_door_dimmer_2",
        "switch.kitchen_island_lights": "switch.kitchen_island_lights_2",
        "switch.kitchen_kitchen_flood_lights_recessed": "switch.kitchen_kitchen_flood_lights_recessed_2",
        "light.laundry_room_laundry_room_dimmer": "light.laundry_room_laundry_room_dimmer_2",
        "switch.living_room_living_room_fan": "switch.living_room_living_room_fan_2",
        "switch.living_room_living_room_flood_lights": "switch.living_room_living_room_flood_lights_2",
        "light.master_bedroom_master_bedroom_dimmer": "light.master_bedroom_master_bedroom_spotlight_dimmer",
        "switch.master_bedroom_master_fan": "switch.master_bedroom_master_fan_2",
        "light.stairs_stairs": "light.stairs_stairs_2",
        "switch.kitchen_upper_cabinet_lighting": "switch.kitchen_upper_cabinet_lighting_2",
        "light.hallway_upstairs_hallway_lights": "light.hallway_upstairs_hallway_lights_2",
        "switch.loft_upstairs_loft_fan": "switch.loft_upstairs_loft_fan_2",
    }
    listed = set(referenced)
    if listed.intersection(migrated):
        raise ValueError("Legacy SmartThings Kasa entities still shown: " +
                         ", ".join(sorted(listed.intersection(migrated))))
    native_primary = set(migrated.values()) | {"switch.office_office"}
    if not native_primary.issubset(listed):
        raise ValueError("Missing Kasa local controls: " + ", ".join(sorted(native_primary - listed)))
    wrong_platforms = {
        e: registry[e].get("platform")
        for e in native_primary
        if e not in registry or registry[e].get("platform") != "tplink"
    }
    if wrong_platforms:
        raise ValueError(f"Unexpected nonnative or missing entity: {wrong_platforms}")
    exposed_missing = expected - entities - {"input_boolean.project_iot_bridge_test"}
    if exposed_missing:
        raise ValueError("Missing exposed HomeKit entities: " + ", ".join(sorted(exposed_missing)))
    exposed_nonlocal = {
        e for e in expected
        if e != "input_boolean.project_iot_bridge_test"
        and registry[e].get("platform") != "tplink"
    }
    if exposed_nonlocal:
        raise ValueError("HomeKit is exposing nonnative Kasa entities: " +
                         ", ".join(sorted(exposed_nonlocal)))
    # Motion switches may be integrated locally, but no global dashboard auto-actions.
    motion = {"switch.first_floor_half_bathroom_half_bathroom",
              "switch.master_bedroom_master_closet",
              "switch.master_bedroom_master_bathroom_motion"}
    if listed.intersection(motion):
        raise ValueError("Motion-aware device unexpectedly added to main control view")
    print("PASS: 16 non-motion Kasa dashboard controls are native TP-Link (platform verified)")
    print(f"PASS: {len(paths)} dashboard views; {len(set(referenced))} known entity IDs")
    print("PASS: HomeKit includes only virtual test, native Office and 3 user-verified dimmers")
    print("PASS: no unrecognized or disabled dashboard entity IDs")
    print("Platforms: standard Kasa loads now native; thermostats/TVs remain on existing integrations")
    if registration is None:
        print("INFO: dashboard still staged; no lovelace registration in live config yet")
    else:
        print("PASS: dashboard registered separately from existing Overview")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(run())
    except (AssertionError, ValueError, OSError, yaml.YAMLError, TemplateSyntaxError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        raise SystemExit(1)
