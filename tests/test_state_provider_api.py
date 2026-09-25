import asyncio
import importlib

from iot_discovery.kasa_runtime import KasaState
from iot_discovery.models import DeviceRecord
from iot_discovery.state_providers import StateProviderRead


class FakeRegistry:
    def __init__(self, device: DeviceRecord) -> None:
        self.device = device

    async def list_devices(self) -> list[DeviceRecord]:
        return [self.device]


def test_generic_provider_state_returns_native_and_normalized_state(monkeypatch):
    app_module = importlib.import_module("iot_discovery.app")
    device = DeviceRecord(
        id="kasa-1",
        names={"Office"},
        capabilities={"kasa.local", "power.switch"},
    )
    native = KasaState(
        device_id=device.id,
        device_name="Office",
        alias="Office",
        model="HS200",
        is_on=True,
    )

    async def fake_read(target, provider_id, *, timeout=3.0):
        assert target is device
        assert provider_id == "kasa-local"
        assert timeout == 4.0
        return StateProviderRead(
            provider_id="kasa-local",
            state=native,
            normalized_values={"power.on": True},
        )

    async def fake_publish(device_id, source, values, stale_after_seconds):
        assert device_id == device.id
        assert source == "kasa-local"
        assert values == {"power.on": True}
        return {
            "device_id": device_id,
            "fields": {"power.on": {"value": True, "source": source}},
        }

    monkeypatch.setattr(app_module, "registry", FakeRegistry(device))
    monkeypatch.setattr(app_module, "read_state_provider", fake_read)
    monkeypatch.setattr(app_module, "_publish_live_state", fake_publish)
    payload = asyncio.run(
        app_module.provider_state(device.id, "kasa-local", timeout=4.0)
    )
    assert payload["provider_id"] == "kasa-local"
    assert payload["state"]["is_on"] is True
    assert payload["normalized_values"] == {"power.on": True}
    assert payload["live_state"]["fields"]["power.on"]["value"] is True
