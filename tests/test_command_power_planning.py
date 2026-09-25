import pytest

from iot_discovery.commands import plan_device_command
from iot_discovery.models import DeviceRecord


def kasa_switch() -> DeviceRecord:
    return DeviceRecord(
        id="kasa-switch-1",
        names={"Office"},
        category="smart_home",
        device_type="smart_switch",
        capabilities={"kasa.local", "power.switch"},
    )


def kasa_dimmer() -> DeviceRecord:
    return DeviceRecord(
        id="kasa-dimmer-1",
        names={"Front Door Dimmer"},
        category="smart_home",
        device_type="smart_switch",
        capabilities={"kasa.local", "power.switch", "kasa.dimmer"},
    )


def test_kasa_power_plan_is_normalized_and_non_executable(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_CONTROL_ENABLED", raising=False)
    plan = plan_device_command(kasa_switch(), "power.set", {"on": True})
    assert plan.adapter_id == "kasa-local"
    assert plan.protocol == "kasa"
    assert plan.parameters == {"on": True}
    assert plan.transport_details == {"method": "turn_on", "arguments": {}}
    assert plan.dry_run is True
    assert plan.policy_allowed is False
    assert plan.adapter_implemented is True
    assert plan.executor_enabled is False
    assert plan.executable is False
    assert any("provider gate" in reason for reason in plan.reasons)


def test_kasa_power_off_plan_maps_to_turn_off():
    plan = plan_device_command(kasa_switch(), "power.set", {"state": False})
    assert plan.parameters == {"on": False}
    assert plan.transport_details["method"] == "turn_off"


def test_kasa_dimmer_brightness_plan_is_normalized_and_non_executable():
    plan = plan_device_command(
        kasa_dimmer(), "light.set_brightness", {"brightness": 34}
    )
    assert plan.adapter_id == "kasa-local"
    assert plan.parameters == {"brightness": 34}
    assert plan.transport_details == {
        "method": "set_brightness",
        "arguments": {"brightness": 34},
    }
    assert plan.adapter_implemented is True
    assert plan.executor_enabled is False
    assert plan.executable is False


def test_non_dimmer_rejects_brightness_adapter_match():
    plan = plan_device_command(
        kasa_switch(), "light.set_brightness", {"brightness": 50}
    )
    assert plan.adapter_id is None
    assert plan.executable is False
    assert any("No matched adapter" in reason for reason in plan.reasons)


def test_kasa_stays_non_executable_even_with_policy_scopes(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", "kasa-local")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", "power.set")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", "kasa-switch-1")
    plan = plan_device_command(kasa_switch(), "power.set", {"on": True})
    assert plan.policy_allowed is True
    assert plan.adapter_implemented is True
    assert plan.executor_enabled is False
    assert plan.executable is False
    assert any("provider gate" in reason for reason in plan.reasons)


@pytest.mark.parametrize("parameters", [{"on": 1}, {"on": "true"}, {}])
def test_power_set_requires_real_boolean(parameters):
    with pytest.raises(ValueError, match="boolean on"):
        plan_device_command(kasa_switch(), "power.set", parameters)


@pytest.mark.parametrize("value", [-1, 101])
def test_brightness_rejects_out_of_range(value):
    with pytest.raises(ValueError, match="between 0 and 100"):
        plan_device_command(
            kasa_dimmer(), "light.set_brightness", {"brightness": value}
        )


def test_brightness_rejects_boolean():
    with pytest.raises(ValueError, match="integer from 0 to 100"):
        plan_device_command(
            kasa_dimmer(), "light.set_brightness", {"brightness": True}
        )


def test_kasa_plan_reports_provider_gate_when_deliberately_enabled(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")
    monkeypatch.delenv("IOT_DISCOVERY_CONTROL_ENABLED", raising=False)
    plan = plan_device_command(kasa_switch(), "power.set", {"on": True})
    assert plan.adapter_implemented is True
    assert plan.executor_enabled is True
    assert plan.policy_allowed is False
    assert plan.dry_run is True
    assert plan.executable is False
    assert any("control grant authorization" in reason for reason in plan.reasons)
