import asyncio
from datetime import datetime, timedelta, timezone

from iot_discovery.control_readiness import assess_control_readiness
from iot_discovery.live_state import LiveStateStore
from iot_discovery.models import DeviceRecord


def office_switch() -> DeviceRecord:
    return DeviceRecord(
        id="office-1",
        names={"Office"},
        ip_addresses={"192.168.99.107"},
        mac_addresses={"48:22:54:2e:65:95"},
        capabilities={"kasa.local", "power.switch"},
        model="HS200",
        device_type="smart_switch",
        category="smart_home",
    )


async def live_power(value: bool, *, stale: bool = False):
    store = LiveStateStore()
    observed = datetime.now(timezone.utc) - (timedelta(minutes=10) if stale else timedelta(seconds=1))
    await store.update(
        "office-1", "kasa-local", {"power.on": value},
        stale_after_seconds=300, observed_at=observed,
    )
    return await store.get("office-1")

def enable_full_canary_chain(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", "kasa-local")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", "power.set")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", "office-1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_TOKEN", "test-token")


def test_readiness_reports_current_state_and_default_closed_gates(monkeypatch):
    for name in (
        "IOT_DISCOVERY_CONTROL_ENABLED",
        "IOT_DISCOVERY_KASA_WRITE_ENABLED",
        "IOT_DISCOVERY_CONTROL_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    live = asyncio.run(live_power(True))
    result = assess_control_readiness(office_switch(), "power.set", {"on": False}, live)
    assert result.identity_ready is True
    assert result.current_value is True
    assert result.desired_value is False
    assert result.change_needed is True
    assert result.state_fresh is True
    assert result.executor_implemented is True
    assert result.executor_enabled is False
    assert result.activation_ready is False
    assert any("provider gate" in item for item in result.blockers)
    assert any("disabled by default" in item for item in result.blockers)

def test_readiness_becomes_activation_ready_only_with_full_chain(monkeypatch):
    enable_full_canary_chain(monkeypatch)
    live = asyncio.run(live_power(True))
    result = assess_control_readiness(office_switch(), "power.set", {"on": False}, live)
    assert result.executor_enabled is True
    assert result.global_control_enabled is True
    assert result.device_scope_allowed is True
    assert result.adapter_scope_allowed is True
    assert result.operation_scope_allowed is True
    assert result.control_token_configured is True
    assert result.change_needed is True
    assert result.blockers == []
    assert result.activation_ready is True


def test_noop_request_is_not_activation_ready(monkeypatch):
    enable_full_canary_chain(monkeypatch)
    live = asyncio.run(live_power(True))
    result = assess_control_readiness(office_switch(), "power.set", {"on": True}, live)
    assert result.change_needed is False
    assert result.activation_ready is False
    assert any("already matches" in item for item in result.notes)


def test_stale_state_blocks_canary_activation(monkeypatch):
    enable_full_canary_chain(monkeypatch)
    live = asyncio.run(live_power(True, stale=True))
    result = assess_control_readiness(office_switch(), "power.set", {"on": False}, live)
    assert result.state_fresh is False
    assert result.activation_ready is False
    assert any("stale" in item for item in result.blockers)

def test_missing_kasa_identity_evidence_blocks_activation(monkeypatch):
    enable_full_canary_chain(monkeypatch)
    device = office_switch()
    device.mac_addresses = set()
    live = asyncio.run(live_power(True))
    result = assess_control_readiness(device, "power.set", {"on": False}, live)
    assert result.identity_ready is False
    assert result.activation_ready is False
    assert any("identity/address" in item for item in result.blockers)


def test_expected_canary_ip_is_bound_fail_closed(monkeypatch):
    enable_full_canary_chain(monkeypatch)
    live = asyncio.run(live_power(True))
    good = assess_control_readiness(
        office_switch(), "power.set", {"on": False}, live,
        expected_ip="192.168.99.107",
    )
    assert good.expected_ip_matches is True
    assert good.activation_ready is True
    bad = assess_control_readiness(
        office_switch(), "power.set", {"on": False}, live,
        expected_ip="192.168.99.250",
    )
    assert bad.expected_ip_matches is False
    assert bad.activation_ready is False
    assert any("Expected canary IP" in item for item in bad.blockers)
