import asyncio
import importlib

from iot_discovery.live_state import LiveStateStore
from iot_discovery.lg_webos_runtime import LGWebOSCredentialStatus, LGWebOSState
from iot_discovery.models import DeviceRecord
from iot_discovery.state_providers import StateProviderRead


class FakeRegistry:
    def __init__(self, device):
        self.device = device
    async def list_devices(self):
        return [self.device]


def device():
    return DeviceRecord(
        id="lg-1", names={"LG webOS TV"}, vendor="LG",
        capabilities={"media.upnp_renderer"},
    )


def status(configured):
    return LGWebOSCredentialStatus(
        configured=configured, client_key_configured=configured,
        certificate_pin_configured=configured, source="test",
    )


def test_lg_refresh_is_dormant_without_credentials(monkeypatch):
    app = importlib.import_module("iot_discovery.app")
    monkeypatch.setattr(app, "registry", FakeRegistry(device()))
    monkeypatch.setattr(app, "current_lg_webos_credential_status", lambda: status(False))
    result = asyncio.run(app._refresh_lg_live_state_internal("test"))
    assert result["configured"] is False
    assert result["eligible"] == 1
    assert result["attempted"] == 0


def test_lg_refresh_publishes_read_only_values(monkeypatch):
    app = importlib.import_module("iot_discovery.app")
    target = device()
    store = LiveStateStore()
    monkeypatch.setattr(app, "registry", FakeRegistry(target))
    monkeypatch.setattr(app, "live_state", store)
    monkeypatch.setattr(app, "current_lg_webos_credential_status", lambda: status(True))

    async def fake_read(item, provider_id, *, timeout=3.0):
        assert item is target
        assert provider_id == "lg-webos-ssap"
        return StateProviderRead(
            provider_id=provider_id,
            state=LGWebOSState(verified=True, registered=True, volume=41, muted=False, power_on=True),
            normalized_values={"media.volume": 41, "media.muted": False, "power.on": True},
            replace_source=False,
        )

    monkeypatch.setattr(app, "read_state_provider", fake_read)
    result = asyncio.run(app._refresh_lg_live_state_internal("test"))
    snapshot = asyncio.run(store.get(target.id))
    assert result["updated"] == 1
    assert snapshot.fields["media.volume"].value == 41
    assert snapshot.fields["media.volume"].source == "lg-webos-ssap"
    assert snapshot.fields["media.muted"].value is False
