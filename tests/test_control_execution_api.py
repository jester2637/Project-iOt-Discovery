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


def test_authorized_unregistered_executor_is_audited_and_rejected(monkeypatch):
    app_module = importlib.import_module("iot_discovery.app")
    device = DeviceRecord(
        id="kasa-switch-1",
        names={"Office"},
        capabilities={"kasa.local", "power.switch"},
    )
    store = FakeStore()
    monkeypatch.setattr(app_module, "registry", FakeRegistry(device))
    monkeypatch.setattr(app_module, "STORE", store)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", "kasa-local")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", "power.set")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", device.id)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_TOKEN", "control-secret")

    request = app_module.CommandPlanRequest(
        operation="power.set",
        parameters={"on": True},
    )
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            app_module.execute_command(
                device.id,
                request,
                authorization="Bearer control-secret",
            )
        )

    assert exc_info.value.status_code == 501
    assert "kasa-local" in str(exc_info.value.detail)
    assert len(store.audits) == 1
    assert store.audits[0]["device_id"] == device.id
    assert store.audits[0]["adapter_id"] == "kasa-local"
    assert store.audits[0]["operation"] == "power.set"
    assert store.audits[0]["outcome"] == "unsupported"
