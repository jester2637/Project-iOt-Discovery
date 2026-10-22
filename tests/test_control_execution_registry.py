import asyncio

import pytest

from iot_discovery.control_authorization import ControlAuthorization
from iot_discovery.control_execution import (
    ControlExecutionTimeout,
    ControlExecutorDisabled,
    ControlExecutorNotImplemented,
    control_executor_catalog,
    control_executor_enabled,
    execute_control_command,
    has_control_executor,
)
from iot_discovery.models import DeviceRecord


def allowed(adapter_id: str, operation: str, device_id: str) -> ControlAuthorization:
    return ControlAuthorization(
        device_id=device_id,
        adapter_id=adapter_id,
        operation=operation,
        allowed=True,
        token_configured=True,
        token_valid=True,
        policy_enabled=True,
        device_allowed=True,
        adapter_allowed=True,
        operation_allowed=True,
    )


def enable_policy(monkeypatch, adapter_id: str, operation: str, device_id: str):
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", adapter_id)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", operation)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", device_id)


def kasa_switch() -> DeviceRecord:
    return DeviceRecord(
        id="kasa-switch-1",
        names={"Office"},
        capabilities={"kasa.local", "power.switch"},
    )


def test_registry_contains_gated_kasa_executor(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", raising=False)
    rows = {item["adapter_id"]: item for item in control_executor_catalog()}
    assert rows["kasa-local"]["implemented"] is True
    assert rows["kasa-local"]["enabled"] is False
    assert rows["kasa-local"]["enable_env"] == "IOT_DISCOVERY_KASA_WRITE_ENABLED"
    assert rows["upnp-av"]["enabled"] is True
    assert has_control_executor("upnp-av") is True
    assert has_control_executor("kasa-local") is True
    assert control_executor_enabled("kasa-local") is False


def test_kasa_execution_is_blocked_by_provider_gate(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", raising=False)
    device = kasa_switch()
    enable_policy(monkeypatch, "kasa-local", "power.set", device.id)
    decision = allowed("kasa-local", "power.set", device.id)
    with pytest.raises(ControlExecutorDisabled, match="provider gate"):
        asyncio.run(
            execute_control_command(
                device, "kasa-local", "power.set", {"on": True},
                authorization=decision,
            )
        )


def test_executor_rejects_mismatched_authorization_before_dispatch():
    device = kasa_switch()
    decision = allowed("upnp-av", "media.stop", device.id)
    with pytest.raises(PermissionError, match="different adapter"):
        asyncio.run(
            execute_control_command(
                device,
                "kasa-local",
                "power.set",
                {"on": True},
                authorization=decision,
            )
        )


def test_registered_upnp_executor_dispatches_through_registry(monkeypatch):
    from iot_discovery import upnp_runtime

    device = DeviceRecord(
        id="tv-1",
        names={"Living Room TV"},
        capabilities={"media.upnp_renderer"},
    )
    enable_policy(monkeypatch, "upnp-av", "media.stop", device.id)
    decision = allowed("upnp-av", "media.stop", device.id)
    sentinel = object()

    async def fake_executor(target, operation, parameters, *, authorization, timeout):
        assert target is device
        assert operation == "media.stop"
        assert parameters == {}
        assert authorization is decision
        assert timeout == 3.0
        return sentinel

    monkeypatch.setattr(upnp_runtime, "execute_upnp_av_command", fake_executor)
    result = asyncio.run(
        execute_control_command(
            device,
            "upnp-av",
            "media.stop",
            {},
            authorization=decision,
        )
    )
    assert result is sentinel


def test_gated_kasa_executor_dispatches_when_enabled(monkeypatch):
    from iot_discovery import kasa_runtime

    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")
    device = kasa_switch()
    enable_policy(monkeypatch, "kasa-local", "power.set", device.id)
    decision = allowed("kasa-local", "power.set", device.id)
    sentinel = object()

    async def fake_executor(target, operation, parameters, *, authorization, timeout):
        assert target is device
        assert operation == "power.set"
        assert parameters == {"on": True}
        assert authorization is decision
        return sentinel

    monkeypatch.setattr(kasa_runtime, "execute_kasa_command", fake_executor)
    result = asyncio.run(
        execute_control_command(
            device, "kasa-local", "power.set", {"on": True},
            authorization=decision,
        )
    )
    assert result is sentinel


def test_dispatcher_rechecks_current_policy_before_provider(monkeypatch):
    from iot_discovery import kasa_runtime

    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")
    device = kasa_switch()
    decision = allowed("kasa-local", "power.set", device.id)

    async def should_not_execute(*args, **kwargs):
        raise AssertionError("provider executor must not run while global control is disabled")

    monkeypatch.setattr(kasa_runtime, "execute_kasa_command", should_not_execute)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "0")
    with pytest.raises(PermissionError, match="disabled by default"):
        asyncio.run(
            execute_control_command(
                device, "kasa-local", "power.set", {"on": True},
                authorization=decision,
            )
        )


def test_control_execution_has_bounded_overall_deadline(monkeypatch):
    from iot_discovery import kasa_runtime

    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_EXECUTION_DEADLINE_SECONDS", "1")
    device = kasa_switch()
    enable_policy(monkeypatch, "kasa-local", "power.set", device.id)
    decision = allowed("kasa-local", "power.set", device.id)
    cancelled = False

    async def slow_executor(*args, **kwargs):
        nonlocal cancelled
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled = True
            raise

    monkeypatch.setattr(kasa_runtime, "execute_kasa_command", slow_executor)
    with pytest.raises(ControlExecutionTimeout, match="outcome is uncertain"):
        asyncio.run(execute_control_command(
            device, "kasa-local", "power.set", {"on": True}, authorization=decision,
        ))
    assert cancelled is True


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("garbage", 10.0), ("0", 1.0), ("0.25", 1.0), ("12.5", 12.5), ("999", 60.0)],
)
def test_control_execution_deadline_is_safely_bounded(monkeypatch, raw, expected):
    from iot_discovery.control_execution import control_execution_deadline_seconds

    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_EXECUTION_DEADLINE_SECONDS", raw)
    assert control_execution_deadline_seconds() == expected
