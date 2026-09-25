import asyncio
from datetime import datetime, timezone

import pytest

from iot_discovery.control_readiness import assess_control_readiness
from iot_discovery.control_sessions import (
    SafeControlProfile,
    build_safe_control_session,
    safe_control_profile,
    safe_control_profile_catalog,
    validate_profile_identity,
)
from iot_discovery.live_state import LiveStateStore
from iot_discovery.models import DeviceRecord


def office_device() -> DeviceRecord:
    profile = safe_control_profile("office-power-roundtrip")
    return DeviceRecord(
        id=profile.device_id,
        names={"Office"},
        ip_addresses={"192.168.99.107"},
        mac_addresses={"48:22:54:2e:65:95"},
        capabilities={"kasa.local", "power.switch"},
        model="HS200",
        device_type="smart_switch",
        category="smart_home",
    )


async def live_state(device_id: str, values: dict[str, object]):
    store = LiveStateStore()
    await store.update(
        device_id, "kasa-local", values,
        stale_after_seconds=300,
        observed_at=datetime.now(timezone.utc),
    )
    return await store.get(device_id)


def test_registered_office_profile_builds_recovery_from_live_baseline():
    profile = safe_control_profile("office-power-roundtrip")
    device = office_device()
    live = asyncio.run(live_state(device.id, {"power.on": True}))
    readiness = assess_control_readiness(
        device, profile.operation, profile.target_parameters, live,
        expected_ip=profile.expected_ip, expected_mac=profile.expected_mac,
    )
    session = build_safe_control_session(profile, device, readiness, live)
    assert session.target_parameters == {"on": False}
    assert session.baseline_parameters == {"on": True}
    assert session.state_key == "power.on"
    assert session.baseline_value is True
    assert session.target_value is False


def test_brightness_session_recovers_to_arbitrary_captured_baseline():
    profile = SafeControlProfile(
        profile_id="dimmer-test",
        display_name="Dimmer test",
        device_id="dimmer-1",
        adapter_id="kasa-local",
        operation="light.set_brightness",
        target_parameters={"brightness": 50},
        expected_ip="192.168.99.88",
        expected_mac="aa:bb:cc:dd:ee:ff",
        expected_model="KS220",
        required_capabilities={"kasa.local", "kasa.dimmer"},
    )
    device = DeviceRecord(
        id="dimmer-1", names={"Dimmer"}, ip_addresses={"192.168.99.88"},
        mac_addresses={"aa:bb:cc:dd:ee:ff"}, model="KS220",
        capabilities={"kasa.local", "kasa.dimmer", "power.switch"},
        device_type="dimmer", category="smart_home",
    )
    live = asyncio.run(live_state(device.id, {"light.brightness": 73}))
    readiness = assess_control_readiness(
        device, profile.operation, profile.target_parameters, live,
        expected_ip=profile.expected_ip, expected_mac=profile.expected_mac,
    )
    session = build_safe_control_session(profile, device, readiness, live)
    assert session.target_parameters == {"brightness": 50}
    assert session.baseline_parameters == {"brightness": 73}
    assert session.baseline_value == 73


def test_profile_identity_mismatch_fails_closed():
    profile = safe_control_profile("office-power-roundtrip")
    device = office_device()
    device.ip_addresses = {"192.168.99.250"}
    with pytest.raises(ValueError, match="Expected profile IP"):
        validate_profile_identity(profile, device)


def test_noop_target_cannot_build_safe_control_session():
    profile = safe_control_profile("office-power-roundtrip")
    device = office_device()
    live = asyncio.run(live_state(device.id, {"power.on": False}))
    readiness = assess_control_readiness(
        device, profile.operation, profile.target_parameters, live,
        expected_ip=profile.expected_ip, expected_mac=profile.expected_mac,
    )
    with pytest.raises(ValueError, match="differ from the fresh baseline"):
        build_safe_control_session(profile, device, readiness, live)


def test_profile_catalog_is_read_only_data_surface():
    catalog = safe_control_profile_catalog()
    assert [item["profile_id"] for item in catalog] == ["office-power-roundtrip", "laundry-brightness-roundtrip"]
    assert catalog[0]["operation"] == "power.set"
    assert catalog[0]["target_parameters"] == {"on": False}


def test_baseline_state_provider_must_match_profile_binding():
    profile = safe_control_profile("office-power-roundtrip")
    device = office_device()
    live = asyncio.run(live_state(device.id, {"power.on": True}))
    readiness = assess_control_readiness(
        device, profile.operation, profile.target_parameters, live,
        expected_ip=profile.expected_ip, expected_mac=profile.expected_mac,
    ).model_copy(update={"state_source": "some-other-provider"})
    with pytest.raises(ValueError, match="Baseline state source mismatch"):
        build_safe_control_session(profile, device, readiness, live)


def laundry_device() -> DeviceRecord:
    profile = safe_control_profile("laundry-brightness-roundtrip")
    return DeviceRecord(
        id=profile.device_id, names={"Laundry Room Dimmer"},
        ip_addresses={"192.168.99.6"}, mac_addresses={"9c:a2:f4:b7:30:be"},
        capabilities={"kasa.local", "kasa.dimmer", "power.switch"},
        model="KS230", device_type="smart_switch", category="smart_home",
    )


def test_registered_laundry_profile_captures_brightness_and_power_recovery():
    profile = safe_control_profile("laundry-brightness-roundtrip")
    device = laundry_device()
    live = asyncio.run(live_state(device.id, {"light.brightness": 72, "power.on": False}))
    readiness = assess_control_readiness(
        device, profile.operation, profile.target_parameters, live,
        expected_ip=profile.expected_ip, expected_mac=profile.expected_mac,
    )
    session = build_safe_control_session(profile, device, readiness, live)
    assert session.target_parameters == {"brightness": 50}
    assert session.baseline_parameters == {"brightness": 72}
    assert session.baseline_state == {"power.on": False}
    assert [item.model_dump(mode="json") for item in session.recovery_commands] == [
        {"operation": "light.set_brightness", "parameters": {"brightness": 72}},
        {"operation": "power.set", "parameters": {"on": False}},
    ]
    assert session.allowed_operations == {"light.set_brightness", "power.set"}


def test_laundry_profile_rejects_wrong_power_baseline_state():
    profile = safe_control_profile("laundry-brightness-roundtrip")
    device = laundry_device()
    live = asyncio.run(live_state(device.id, {"light.brightness": 72, "power.on": True}))
    readiness = assess_control_readiness(
        device, profile.operation, profile.target_parameters, live,
        expected_ip=profile.expected_ip, expected_mac=profile.expected_mac,
    )
    with pytest.raises(ValueError, match="Required baseline state mismatch"):
        build_safe_control_session(profile, device, readiness, live)
