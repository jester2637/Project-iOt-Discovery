import asyncio

from iot_discovery.models import DiscoverySource, Observation
from iot_discovery.persistence import SQLiteStore
from iot_discovery.registry import DeviceRegistry


def run(coro):
    return asyncio.run(coro)


def test_registry_survives_restart_with_stable_id(tmp_path):
    path = tmp_path / "iot.db"
    first = DeviceRegistry(SQLiteStore(path))
    created = run(first.ingest(Observation(
        source=DiscoverySource.NEIGHBOR,
        ip_addresses={"192.168.1.25"},
        mac_addresses={"00:11:22:33:44:55"},
    )))

    second = DeviceRegistry(SQLiteStore(path))
    devices = run(second.list_devices())
    assert len(devices) == 1
    assert devices[0].id == created.id

    matched = run(second.ingest(Observation(
        source=DiscoverySource.MDNS,
        names={"persistent-device"},
        ip_addresses={"192.168.1.25"},
    )))
    assert matched.id == created.id


def test_observation_history_is_persisted(tmp_path):
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    registry = DeviceRegistry(store)
    device = run(registry.ingest(Observation(
        source=DiscoverySource.BLE,
        names={"sensor"},
        ble_addresses={"AA:BB:CC:DD:EE:FF"},
        metadata={"rssi": -52},
    )))

    history = store.history(device_id=device.id)
    assert store.observation_count() == 1
    assert len(history) == 1
    assert history[0]["device_id"] == device.id
    assert history[0]["source"] == "ble"
    assert history[0]["observation"]["metadata"]["rssi"] == -52


def test_clear_removes_persistent_state(tmp_path):
    path = tmp_path / "iot.db"
    registry = DeviceRegistry(SQLiteStore(path))
    run(registry.ingest(Observation(
        source=DiscoverySource.NEIGHBOR,
        ip_addresses={"192.168.1.30"},
        mac_addresses={"00:11:22:33:44:66"},
    )))

    run(registry.clear())

    restarted = DeviceRegistry(SQLiteStore(path))
    assert run(restarted.list_devices()) == []
    assert SQLiteStore(path).observation_count() == 0


def test_control_audit_is_persisted_without_secrets(tmp_path):
    store = SQLiteStore(tmp_path / "iot.db")
    row_id = store.save_control_audit(
        device_id="tv-1",
        adapter_id="upnp-av",
        operation="media.set_volume",
        outcome="denied",
        detail={"reasons": ["token required"]},
    )
    assert row_id > 0
    rows = store.control_audit(limit=10)
    assert len(rows) == 1
    assert rows[0]["device_id"] == "tv-1"
    assert rows[0]["outcome"] == "denied"
    assert rows[0]["detail"] == {"reasons": ["token required"]}
