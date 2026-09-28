import asyncio
import importlib

from iot_discovery.live_state import LiveStateStore
from iot_discovery.models import DeviceRecord
from iot_discovery.state_providers import StateProviderRead
from iot_discovery.tv_native_runtime import SamsungTVInfoState


class FakeRegistry:
    def __init__(self, device):
        self.device = device

    async def list_devices(self):
        return [self.device]


def device():
    return DeviceRecord(
        id="samsung-1", names={"Samsung TU7000 55 TV"}, vendor="Samsung",
        category="media", ip_addresses={"192.168.99.132"},
        capabilities={"media.upnp_renderer"},
    )


def test_samsung_background_refresh_publishes_power_state(monkeypatch):
    app_module = importlib.import_module("iot_discovery.app")
    target = device()
    store = LiveStateStore()

    async def fake_read(item, provider_id, *, timeout=3.0):
        assert item is target
        assert provider_id == "samsung-tv-websocket"
        return StateProviderRead(
            provider_id=provider_id,
            state=SamsungTVInfoState(verified=True, power_on=True),
            normalized_values={"power.on": True}, replace_source=False,
        )

    monkeypatch.setattr(app_module, "registry", FakeRegistry(target))
    monkeypatch.setattr(app_module, "live_state", store)
    monkeypatch.setattr(app_module, "read_state_provider", fake_read)
    result = asyncio.run(app_module._refresh_samsung_live_state_internal("test"))
    snapshot = asyncio.run(store.get(target.id))
    assert result["attempted"] == 1
    assert result["updated"] == 1
    assert result["unavailable"] == 0
    assert snapshot.fields["power.on"].value is True
    assert snapshot.fields["power.on"].source == "samsung-tv-websocket"


def test_samsung_unavailable_does_not_create_state(monkeypatch):
    app_module = importlib.import_module("iot_discovery.app")
    target = device()
    store = LiveStateStore()

    async def fake_read(*args, **kwargs):
        return StateProviderRead(
            provider_id="samsung-tv-websocket",
            state=SamsungTVInfoState(verified=False, error="ConnectTimeout"),
            normalized_values={}, replace_source=False,
        )

    monkeypatch.setattr(app_module, "registry", FakeRegistry(target))
    monkeypatch.setattr(app_module, "live_state", store)
    monkeypatch.setattr(app_module, "read_state_provider", fake_read)
    result = asyncio.run(app_module._refresh_samsung_live_state_internal("test"))
    snapshot = asyncio.run(store.get(target.id))
    assert result["updated"] == 0
    assert result["unavailable"] == 1
    assert result["errors"][target.id] == {
        "category": "adapter_unavailable", "reason": "ConnectTimeout"
    }
    assert snapshot.available is False
