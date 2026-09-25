import pytest

from iot_discovery import command_planners
from iot_discovery.command_planners import (
    CommandPlannerAmbiguous,
    CommandPlannerOperationSpec,
    CommandPlannerSpec,
    command_planner_catalog,
    match_command_planner,
)
from iot_discovery.models import DeviceRecord


def device(*capabilities: str) -> DeviceRecord:
    return DeviceRecord(id="device-1", capabilities=set(capabilities))


def test_command_planner_catalog_is_non_mutating():
    catalog = command_planner_catalog()
    assert {item["adapter_id"] for item in catalog} == {"kasa-local", "upnp-av"}
    assert all(item["mutating"] is False for item in catalog)


def test_command_planner_registry_is_immutable():
    with pytest.raises(TypeError):
        command_planners._COMMAND_PLANNERS["new"] = command_planners._COMMAND_PLANNERS["upnp-av"]


def test_command_planner_matches_capability_and_operation():
    kasa = match_command_planner(device("kasa.local", "power.switch"), "power.set")
    upnp = match_command_planner(device("media.upnp_renderer"), "media.play")
    assert kasa is not None and kasa.adapter_id == "kasa-local"
    assert upnp is not None and upnp.adapter_id == "upnp-av"


def test_command_planner_requires_full_capability_set():
    assert match_command_planner(device("kasa.local"), "power.set") is None
    assert match_command_planner(device("kasa.local", "power.switch"), "light.set_brightness") is None


def test_ambiguous_command_planner_fails_closed(monkeypatch):
    operation = CommandPlannerOperationSpec("power.set", frozenset({"power.switch"}))
    first = CommandPlannerSpec("first", "x", (operation,), "iot_discovery.command_planners", "_plan_kasa")
    second = CommandPlannerSpec("second", "y", (operation,), "iot_discovery.command_planners", "_plan_kasa")
    monkeypatch.setattr(command_planners, "_COMMAND_PLANNERS", {"first": first, "second": second})
    with pytest.raises(CommandPlannerAmbiguous, match="Multiple command planners"):
        match_command_planner(device("power.switch"), "power.set")


def test_mutating_command_planner_fails_closed(monkeypatch):
    operation = CommandPlannerOperationSpec("power.set", frozenset({"power.switch"}))
    blocked = CommandPlannerSpec(
        "blocked", "x", (operation,), "iot_discovery.command_planners", "_plan_kasa", mutating=True
    )
    monkeypatch.setattr(command_planners, "_COMMAND_PLANNERS", {"blocked": blocked})
    with pytest.raises(PermissionError, match="marked mutating"):
        match_command_planner(device("power.switch"), "power.set")
