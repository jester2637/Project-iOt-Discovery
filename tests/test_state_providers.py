import asyncio

import pytest

from iot_discovery import kasa_runtime, live_state, state_providers as provider_module, upnp_runtime
from iot_discovery.models import DeviceRecord
from iot_discovery.state_providers import (
    StateProviderNotImplemented,
    read_state_provider,
    state_provider_catalog,
    supports_state_provider,
)


def kasa_device() -> DeviceRecord:
    return DeviceRecord(
        id="kasa-1",
        names={"Office"},
        capabilities={"kasa.local", "power.switch"},
    )


def test_state_provider_catalog_is_read_only_and_vendor_neutral():
    catalog = state_provider_catalog()
    assert [item["provider_id"] for item in catalog] == ["kasa-local", "lg-webos-ssap", "samsung-tv-websocket", "upnp-av"]
    assert all(item["read_only"] is True for item in catalog)
    assert all(set(item) == {"provider_id", "title", "capability", "read_only"} for item in catalog)



def test_state_provider_registry_mapping_is_immutable():
    with pytest.raises(TypeError):
        provider_module._STATE_PROVIDERS["new-provider"] = (
            provider_module._STATE_PROVIDERS["kasa-local"]
        )

def test_provider_support_uses_discovery_capability_and_vendor_fingerprint():
    device = kasa_device()
    assert supports_state_provider(device, "kasa-local") is True
    assert supports_state_provider(device, "upnp-av") is False

    samsung = DeviceRecord(
        id="tv-1", names={"Samsung TU7000 55 TV"}, vendor="Samsung",
        capabilities={"media.upnp_renderer"},
    )
    generic = DeviceRecord(
        id="tv-2", names={"Generic TV"}, capabilities={"media.upnp_renderer"},
    )
    assert supports_state_provider(samsung, "samsung-tv-websocket") is True
    assert supports_state_provider(generic, "samsung-tv-websocket") is False

    lg = DeviceRecord(
        id="tv-3", names={"LG webOS TV"}, vendor="LG",
        capabilities={"media.upnp_renderer"},
    )
    assert supports_state_provider(lg, "lg-webos-ssap") is True
    assert supports_state_provider(generic, "lg-webos-ssap") is False


def test_unknown_state_provider_fails_closed():
    with pytest.raises(StateProviderNotImplemented, match="unknown-provider"):
        asyncio.run(read_state_provider(kasa_device(), "unknown-provider"))


def test_kasa_provider_dispatches_reader_and_normalizer(monkeypatch):
    device = kasa_device()
    sentinel = object()

    async def fake_read(target, timeout=3.0):
        assert target is device
        assert timeout == 4.0
        return sentinel

    def fake_normalize(state):
        assert state is sentinel
        return {"power.on": True}

    monkeypatch.setattr(kasa_runtime, "read_kasa_state", fake_read)
    monkeypatch.setattr(live_state, "kasa_state_values", fake_normalize)
    result = asyncio.run(read_state_provider(device, "kasa-local", timeout=4.0))
    assert result.provider_id == "kasa-local"
    assert result.state is sentinel
    assert result.normalized_values == {"power.on": True}


def test_upnp_provider_uses_partial_merge_semantics(monkeypatch):
    device = DeviceRecord(
        id="tv-1", names={"TV"}, capabilities={"media.upnp_renderer"},
    )
    state = upnp_runtime.UpnpAVState(
        verified=True, transport_state="STOPPED",
    )

    async def fake_read(target, timeout=3.0):
        assert target is device
        return state

    monkeypatch.setattr(upnp_runtime, "read_upnp_av_state", fake_read)
    result = asyncio.run(read_state_provider(device, "upnp-av"))
    assert result.normalized_values == {"media.transport_state": "STOPPED"}
    assert result.replace_source is False
