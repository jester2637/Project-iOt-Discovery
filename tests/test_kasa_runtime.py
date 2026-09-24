import asyncio

import pytest

from iot_discovery import kasa_runtime
from iot_discovery.kasa_runtime import KasaCredentialsNotConfigured, read_kasa_state
from iot_discovery.models import DeviceRecord


class FakeProtocol:
    async def close(self):
        return None


class FakeFeature:
    value = 42


class FakeDevice:
    mac = "48:22:54:aa:bb:cc"
    model = "HS220"
    is_on = True
    features = {"brightness": FakeFeature()}
    protocol = FakeProtocol()
    updated = False

    async def update(self):
        self.updated = True


def _device() -> DeviceRecord:
    return DeviceRecord(
        id="kasa-1",
        names={"Kasa Test"},
        ip_addresses={"192.168.1.44"},
        mac_addresses={"48:22:54:aa:bb:cc"},
        capabilities={"kasa.local", "kasa.dimmer"},
        model="HS220",
        device_type="smart_switch",
        category="smart_home",
    )


def test_kasa_state_fails_before_network_without_credentials(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_KASA_USERNAME", raising=False)
    monkeypatch.delenv("IOT_DISCOVERY_KASA_PASSWORD", raising=False)

    async def should_not_run(*args, **kwargs):
        raise AssertionError("network discovery must not run without credentials")

    monkeypatch.setattr(kasa_runtime.Discover, "discover_single", should_not_run)
    with pytest.raises(KasaCredentialsNotConfigured):
        asyncio.run(read_kasa_state(_device(), timeout=1.0))


def test_kasa_state_reads_only_after_authenticated_update(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_KASA_USERNAME", "user@example.com")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_PASSWORD", "not-a-real-secret")
    fake = FakeDevice()

    async def fake_single(host, **kwargs):
        assert host == "192.168.1.44"
        assert kwargs["credentials"].username == "user@example.com"
        return fake

    monkeypatch.setattr(kasa_runtime.Discover, "discover_single", fake_single)
    state = asyncio.run(read_kasa_state(_device(), timeout=1.0))
    assert fake.updated is True
    assert state.read_only is True
    assert state.is_on is True
    assert state.brightness == 42
    assert state.model == "HS220"


def test_kasa_state_rejects_mismatched_identity_before_update(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_KASA_USERNAME", "user@example.com")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_PASSWORD", "not-a-real-secret")
    fake = FakeDevice()
    fake.mac = "00:11:22:33:44:55"

    async def fake_single(host, **kwargs):
        return fake

    monkeypatch.setattr(kasa_runtime.Discover, "discover_single", fake_single)
    with pytest.raises(RuntimeError, match="identity verification failed"):
        asyncio.run(read_kasa_state(_device(), timeout=1.0))
    assert fake.updated is False
