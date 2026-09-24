import pytest

from iot_discovery.commands import plan_device_command
from iot_discovery.models import DeviceRecord


def upnp_tv() -> DeviceRecord:
    return DeviceRecord(
        id="tv-1",
        names={"Living Room TV"},
        capabilities={"media.upnp_renderer"},
        category="media",
    )


def test_volume_plan_is_dry_run_and_blocked_by_default(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_CONTROL_ENABLED", raising=False)
    plan = plan_device_command(upnp_tv(), "media.set_volume", {"volume": 12})
    assert plan.adapter_id == "upnp-av"
    assert plan.transport_details["action"] == "SetVolume"
    assert plan.transport_details["arguments"]["DesiredVolume"] == "12"
    assert plan.dry_run is True
    assert plan.policy_allowed is False
    assert plan.executable is False


def test_play_plan_maps_to_avtransport():
    plan = plan_device_command(upnp_tv(), "media.play", {})
    assert plan.transport_details == {
        "service_type": "urn:schemas-upnp-org:service:AVTransport:1",
        "action": "Play",
        "arguments": {"InstanceID": "0", "Speed": "1"},
    }


def test_volume_validation_rejects_out_of_range():
    with pytest.raises(ValueError, match="between 0 and 100"):
        plan_device_command(upnp_tv(), "media.set_volume", {"volume": 101})


def test_explicit_policy_scope_marks_plan_ready_but_still_dry_run(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", "upnp-av")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", "media.stop")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", "tv-1")
    plan = plan_device_command(upnp_tv(), "media.stop", {})
    assert plan.policy_allowed is True
    assert plan.adapter_implemented is True
    assert plan.authorization_required is True
    assert plan.executable is False
    assert any("bearer authorization" in reason for reason in plan.reasons)
