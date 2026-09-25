import asyncio

from iot_discovery import kasa_reconcile
from iot_discovery.kasa_runtime import KasaCredentialStatus, KasaState
from iot_discovery.models import DeviceRecord, DiscoverySource


class FakeRegistry:
    def __init__(self, devices):
        self.devices = devices
        self.ingested = []

    async def list_devices(self):
        return list(self.devices)

    async def ingest(self, observation):
        self.ingested.append(observation)
        return self.devices[0]


def _device() -> DeviceRecord:
    return DeviceRecord(
        id="kasa-1",
        names={"Old Name"},
        ip_addresses={"192.168.1.40"},
        mac_addresses={"48:22:54:aa:bb:cc"},
        capabilities={"kasa.local", "power.switch", "kasa.dimmer"},
        model="KS230",
        device_type="smart_switch",
        category="smart_home",
    )


def test_reconcile_skips_network_without_credentials(monkeypatch):
    registry = FakeRegistry([_device()])
    monkeypatch.setattr(
        kasa_reconcile,
        "current_kasa_credential_status",
        lambda: KasaCredentialStatus(
            configured=False,
            username_configured=False,
            password_configured=False,
            source="none",
        ),
    )

    async def should_not_run(*args, **kwargs):
        raise AssertionError("read_kasa_state must not run without credentials")

    monkeypatch.setattr(kasa_reconcile, "read_kasa_state", should_not_run)
    result = asyncio.run(kasa_reconcile.reconcile_kasa_metadata(registry))
    assert result["configured"] is False
    assert result["attempted"] == 0
    assert registry.ingested == []


def test_reconcile_ingests_authenticated_alias_without_dynamic_state(monkeypatch):
    registry = FakeRegistry([_device()])
    monkeypatch.setattr(
        kasa_reconcile,
        "current_kasa_credential_status",
        lambda: KasaCredentialStatus(
            configured=True,
            username_configured=True,
            password_configured=True,
            source="systemd_credentials",
        ),
    )

    async def fake_read(device, timeout=3.0):
        return KasaState(
            device_id=device.id,
            device_name=device.display_name,
            alias="  Front Door Dimmer  ",
            model="KS230",
            is_on=True,
            brightness=34,
        )

    monkeypatch.setattr(kasa_reconcile, "read_kasa_state", fake_read)
    result = asyncio.run(kasa_reconcile.reconcile_kasa_metadata(registry))
    assert result["updated"] == 1
    assert result["aliases"] == 1
    assert len(registry.ingested) == 1
    observation = registry.ingested[0]
    assert observation.source is DiscoverySource.KASA
    assert observation.names == set()
    assert observation.metadata["authenticated_alias"] == "Front Door Dimmer"
    assert "is_on" not in observation.metadata
    assert "brightness" not in observation.metadata
    assert "kasa.dimmer" in observation.capabilities
