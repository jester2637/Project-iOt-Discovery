import asyncio
import importlib

import pytest
from fastapi import HTTPException

from iot_discovery.models import DeviceRecord


class FakeRegistry:
    def __init__(self, device: DeviceRecord) -> None:
        self.device = device

    async def list_devices(self) -> list[DeviceRecord]:
        return [self.device]


class FakeStore:
    def __init__(self) -> None:
        self.audits: list[dict[str, object]] = []

    def save_control_audit(self, **record):
        self.audits.append(record)
        return len(self.audits)


class FakeResult:
    executed = True
    action = None

    def model_dump(self, mode="json"):
        return {"executed": True}


def set_policy(monkeypatch, device_id, adapter, operation):
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", adapter)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", operation)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", device_id)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_TOKEN", "control-secret")


def test_kasa_cannot_obtain_execution_grant(monkeypatch):
    app_module = importlib.import_module("iot_discovery.app")
    device = DeviceRecord(
        id="kasa-switch-1", names={"Office"},
        capabilities={"kasa.local", "power.switch"},
    )
    store = FakeStore()
    monkeypatch.setattr(app_module, "registry", FakeRegistry(device))
    monkeypatch.setattr(app_module, "STORE", store)
    app_module.control_grants.clear()
    set_policy(monkeypatch, device.id, "kasa-local", "power.set")
    request = app_module.CommandPlanRequest(
        operation="power.set", parameters={"on": True}
    )
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(app_module.issue_control_grant(
            device.id, request, authorization="Bearer control-secret"
        ))
    assert exc_info.value.status_code == 501
    assert store.audits[-1]["outcome"] == "grant_unsupported"


def test_upnp_execution_requires_and_consumes_single_use_grant(monkeypatch):
    app_module = importlib.import_module("iot_discovery.app")
    device = DeviceRecord(
        id="tv-1", names={"Living Room TV"},
        capabilities={"media.upnp_renderer"},
    )
    store = FakeStore()
    monkeypatch.setattr(app_module, "registry", FakeRegistry(device))
    monkeypatch.setattr(app_module, "STORE", store)
    app_module.control_grants.clear()
    set_policy(monkeypatch, device.id, "upnp-av", "media.stop")

    async def fake_execute(*args, **kwargs):
        return FakeResult()

    monkeypatch.setattr(app_module, "execute_control_command", fake_execute)
    request = app_module.CommandPlanRequest(operation="media.stop", parameters={})
    grant = asyncio.run(app_module.issue_control_grant(
        device.id, request, authorization="Bearer control-secret"
    ))
    assert grant["grant"] not in str(store.audits)
    assert store.audits[-1]["outcome"] == "grant_issued"
    result = asyncio.run(app_module.execute_command(
        device.id, request, control_grant=grant["grant"]
    ))
    assert result == {"executed": True}
    with pytest.raises(HTTPException) as replay:
        asyncio.run(app_module.execute_command(
            device.id, request, control_grant=grant["grant"]
        ))
    assert replay.value.status_code == 403
