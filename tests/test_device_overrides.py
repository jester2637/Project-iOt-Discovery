import asyncio

from iot_discovery.models import DeviceRecord, DiscoverySource, Observation
from iot_discovery.persistence import SQLiteStore
from iot_discovery.registry import DeviceRegistry


def run(coro):
    return asyncio.run(coro)


def test_override_survives_restart_and_wins_classification(tmp_path):
    store = SQLiteStore(tmp_path / "iot.db")
    registry = DeviceRegistry(store)
    device = run(registry.ingest(Observation(
        source=DiscoverySource.NEIGHBOR,
        ip_addresses={"192.168.1.50"},
        mac_addresses={"AA:BB:CC:DD:EE:01"},
        vendor="TP-Link Corporation Limited",
    )))
    run(registry.set_override(
        device.id,
        name="Kasa Smart Switch EE01",
        category="smart_home",
        device_type="smart_switch",
        capabilities={"kasa.local"},
        note="user confirmed",
    ))

    restarted = DeviceRegistry(SQLiteStore(tmp_path / "iot.db"))
    loaded = run(restarted.list_devices())[0]
    assert loaded.id == device.id
    assert loaded.display_name == "Kasa Smart Switch EE01"
    assert loaded.category == "smart_home"
    assert loaded.category_confidence == 1.0
    assert loaded.device_type == "smart_switch"
    assert "kasa.local" in loaded.capabilities
    assert loaded.category_evidence == ["user_confirmed_override"]


def test_display_name_prefers_override_name():
    device = DeviceRecord(
        id="device-1",
        names={"raw-name"},
        metadata={"override": {"name": "Confirmed Name"}},
    )
    assert device.display_name == "Confirmed Name"
