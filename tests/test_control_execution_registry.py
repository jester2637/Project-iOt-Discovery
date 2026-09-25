import asyncio

import pytest

from iot_discovery.control_authorization import ControlAuthorization
from iot_discovery.control_execution import (
    ControlExecutorNotImplemented,
    control_executor_catalog,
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


def kasa_switch() -> DeviceRecord:
    return DeviceRecord(
        id="kasa-switch-1",
        names={"Office"},
        capabilities={"kasa.local", "power.switch"},
    )


def test_registry_contains_only_existing_upnp_executor():
    assert control_executor_catalog() == [
        {"adapter_id": "upnp-av", "implemented": True, "mutating": True}
    ]
    assert has_control_executor("upnp-av") is True
    assert has_control_executor("kasa-local") is False


def test_kasa_execution_is_explicitly_unimplemented():
    device = kasa_switch()
    decision = allowed("kasa-local", "power.set", device.id)
    with pytest.raises(ControlExecutorNotImplemented, match="kasa-local"):
        asyncio.run(
            execute_control_command(
                device,
                "kasa-local",
                "power.set",
                {"on": True},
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
