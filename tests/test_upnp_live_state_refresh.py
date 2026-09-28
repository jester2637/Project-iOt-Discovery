import asyncio
import importlib

from iot_discovery.live_state import LiveStateStore
from iot_discovery.models import DeviceRecord
from iot_discovery.state_providers import StateProviderRead
from iot_discovery.upnp_runtime import UpnpActionResult, UpnpAVState


class FakeRegistry:
    def __init__(self, device: DeviceRecord) -> None:
        self.device = device

    async def list_devices(self) -> list[DeviceRecord]:
        return [self.device]


def tv_device() -> DeviceRecord:
    return DeviceRecord(
        id="tv-1", names={"TV"}, model="TV100",
        ip_addresses={"192.168.99.60"}, mac_addresses={"10:20:30:40:50:60"},
        capabilities={"media.upnp_renderer"},
    )


def partial_transport_read() -> StateProviderRead:
    state = UpnpAVState(
        verified=True, transport_state="NO_MEDIA_PRESENT",
        transport_status="OK", transport_speed="1",
        actions=[
            UpnpActionResult(
                service_type="urn:schemas-upnp-org:service:RenderingControl:1",
                action="GetVolume", error="HTTPStatusError: 500 Internal Server Error",
            ),
            UpnpActionResult(
                service_type="urn:schemas-upnp-org:service:AVTransport:1",
                action="GetTransportInfo",
                values={
                    "CurrentTransportState": "NO_MEDIA_PRESENT",
                    "CurrentTransportStatus": "OK", "CurrentSpeed": "1",
                },
            ),
        ],
    )
    return StateProviderRead(
        provider_id="upnp-av", state=state,
        normalized_values={
            "media.transport_state": "NO_MEDIA_PRESENT",
            "media.transport_status": "OK", "media.transport_speed": "1",
        },
        replace_source=False,
    )


def test_upnp_background_refresh_publishes_partial_read(monkeypatch):
    app_module = importlib.import_module("iot_discovery.app")
    device = tv_device()
    store = LiveStateStore()

    async def fake_read(target, provider_id, *, timeout=3.0):
        assert target is device
        assert provider_id == "upnp-av"
        return partial_transport_read()

    monkeypatch.setattr(app_module, "registry", FakeRegistry(device))
    monkeypatch.setattr(app_module, "live_state", store)
    monkeypatch.setattr(app_module, "read_state_provider", fake_read)
    result = asyncio.run(app_module._refresh_upnp_live_state_internal("test"))
    snapshot = asyncio.run(store.get(device.id))

    assert result["attempted"] == 1
    assert result["updated"] == 1
    assert result["partial"] == 1
    assert result["unavailable"] == 0
    assert result["errors"][device.id] == {
        "category": "partial_read", "reason": "HTTPStatusError",
        "actions": [{
            "service_type": "urn:schemas-upnp-org:service:RenderingControl:1",
            "action": "GetVolume", "error_type": "HTTPStatusError",
        }],
    }
    field = snapshot.fields["media.transport_state"]
    assert field.value == "NO_MEDIA_PRESENT"
    assert field.source == "upnp-av"
    assert field.fresh is True


def test_partial_upnp_refresh_does_not_erase_last_known_volume(monkeypatch):
    app_module = importlib.import_module("iot_discovery.app")
    device = tv_device()
    store = LiveStateStore()
    asyncio.run(store.update(
        device.id, "upnp-av", {"media.volume": 27},
        stale_after_seconds=600, replace_source=False,
    ))

    async def fake_read(*args, **kwargs):
        return partial_transport_read()

    monkeypatch.setattr(app_module, "registry", FakeRegistry(device))
    monkeypatch.setattr(app_module, "live_state", store)
    monkeypatch.setattr(app_module, "read_state_provider", fake_read)
    asyncio.run(app_module._refresh_upnp_live_state_internal("test"))
    snapshot = asyncio.run(store.get(device.id))

    assert snapshot.fields["media.volume"].value == 27
    assert snapshot.fields["media.transport_state"].value == "NO_MEDIA_PRESENT"


def test_unavailable_upnp_refresh_preserves_last_known_state(monkeypatch):
    app_module = importlib.import_module("iot_discovery.app")
    device = tv_device()
    store = LiveStateStore()
    asyncio.run(store.update(
        device.id, "upnp-av", {"media.volume": 31},
        stale_after_seconds=600, replace_source=False,
    ))
    unavailable = StateProviderRead(
        provider_id="upnp-av", state=UpnpAVState(verified=False),
        normalized_values={}, replace_source=False,
    )

    async def fake_read(*args, **kwargs):
        return unavailable

    monkeypatch.setattr(app_module, "registry", FakeRegistry(device))
    monkeypatch.setattr(app_module, "live_state", store)
    monkeypatch.setattr(app_module, "read_state_provider", fake_read)
    result = asyncio.run(app_module._refresh_upnp_live_state_internal("test"))
    snapshot = asyncio.run(store.get(device.id))

    assert result["updated"] == 0
    assert result["unavailable"] == 1
    assert result["errors"][device.id] == {
        "category": "adapter_unavailable", "reason": "probe_unverified",
    }
    assert snapshot.fields["media.volume"].value == 31
