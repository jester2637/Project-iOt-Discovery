import asyncio
from datetime import datetime, timedelta, timezone

from iot_discovery.live_state import LiveStateStore
from iot_discovery.models import DiscoverySource, Observation
from iot_discovery.persistence import SQLiteStore
from iot_discovery.registry import DeviceRegistry


def run(coro):
    return asyncio.run(coro)


def make_device(store):
    registry = DeviceRegistry(store)
    return run(registry.ingest(Observation(
        source=DiscoverySource.KASA,
        names={"Kitchen Lights"},
        ip_addresses={"192.168.1.20"},
        mac_addresses={"48:22:54:aa:bb:cc"},
        capabilities={"kasa.local", "power.switch"},
    )))


def test_live_state_survives_store_reconstruction(tmp_path):
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    device = make_device(store)
    state = LiveStateStore(store)
    observed = datetime.now(timezone.utc) - timedelta(seconds=10)
    run(state.update(
        device.id, "kasa-local",
        {"power.on": True, "light.brightness": 44},
        stale_after_seconds=300,
        observed_at=observed,
    ))

    reconstructed = LiveStateStore(SQLiteStore(path))
    snapshot = run(reconstructed.get(device.id))
    assert snapshot.available is True
    assert snapshot.fields["power.on"].value is True
    assert snapshot.fields["light.brightness"].value == 44
    assert snapshot.fields["power.on"].source == "kasa-local"
    assert snapshot.fields["power.on"].fresh is True
    assert snapshot.fields["power.on"].observed_at == observed


def test_reconstructed_state_recomputes_staleness(tmp_path):
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    device = make_device(store)
    state = LiveStateStore(store)
    observed = datetime.now(timezone.utc) - timedelta(seconds=90)
    run(state.update(
        device.id, "kasa-local", {"power.on": False},
        stale_after_seconds=30,
        observed_at=observed,
    ))

    reconstructed = LiveStateStore(SQLiteStore(path))
    snapshot = run(reconstructed.get(device.id))
    assert snapshot.fresh_fields == 0
    assert snapshot.stale_fields == 1
    assert snapshot.fields["power.on"].fresh is False


def test_source_replacement_is_persisted(tmp_path):
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    device = make_device(store)
    state = LiveStateStore(store)
    run(state.update(
        device.id, "kasa-local",
        {"power.on": True, "light.brightness": 50},
        stale_after_seconds=300,
    ))
    run(state.update(
        device.id, "kasa-local", {"power.on": False},
        stale_after_seconds=300,
    ))

    snapshot = run(LiveStateStore(SQLiteStore(path)).get(device.id))
    assert snapshot.fields["power.on"].value is False
    assert "light.brightness" not in snapshot.fields
