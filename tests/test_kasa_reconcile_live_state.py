import asyncio

from iot_discovery import kasa_reconcile
from iot_discovery.kasa_runtime import KasaCredentialStatus, KasaState
from iot_discovery.live_state import LiveStateStore
from iot_discovery.models import DeviceRecord


class FakeRegistry:
    def __init__(self, device):
        self.device = device
        self.ingested = []

    async def list_devices(self):
        return [self.device]

    async def ingest(self, observation):
        self.ingested.append(observation)
        return self.device


def test_metadata_reconcile_seeds_vendor_neutral_live_state(monkeypatch):
    device = DeviceRecord(
        id="kasa-1",
        ip_addresses={"192.168.1.40"},
        mac_addresses={"48:22:54:aa:bb:cc"},
        capabilities={"kasa.local", "power.switch", "kasa.dimmer"},
        model="KS230",
        device_type="smart_switch",
    )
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

    async def fake_read(target, timeout=3.0):
        return KasaState(
            device_id=target.id,
            device_name="Front Door Dimmer",
            alias="Front Door Dimmer",
            model="KS230",
            is_on=False,
            brightness=34,
        )

    monkeypatch.setattr(kasa_reconcile, "read_kasa_state", fake_read)
    store = LiveStateStore()
    registry = FakeRegistry(device)
    result = asyncio.run(kasa_reconcile.reconcile_kasa_metadata(
        registry,
        state_store=store,
        state_stale_after_seconds=300,
    ))
    snapshot = asyncio.run(store.get(device.id))
    assert result["updated"] == 1
    assert snapshot.available is True
    assert snapshot.fields["power.on"].value is False
    assert snapshot.fields["power.on"].source == "kasa-local"
    assert snapshot.fields["light.brightness"].value == 34
    assert snapshot.fresh_fields == 2
