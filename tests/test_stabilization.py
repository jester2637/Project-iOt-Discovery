import asyncio
import threading

import pytest

from iot_discovery.models import DeviceRecord, DiscoverySource, Observation
from iot_discovery.persistence import SQLiteStore
from iot_discovery.registry import AmbiguousIdentityError, DeviceRegistry


def conflicting_registry(store=None):
    registry = DeviceRegistry(store)
    for name, mac in [('a', '00:00:00:00:00:01'), ('b', '00:00:00:00:00:02')]:
        registry._devices[name] = DeviceRecord(
            id=name, ip_addresses={'192.0.2.10'}, mac_addresses={mac},
            service_ids={f'uuid:{name}'},
        )
    registry._rebuild_indexes()
    return registry


def test_ambiguous_replay_does_not_create_or_modify_devices():
    async def scenario():
        registry = conflicting_registry()
        before = {k: v.model_dump() for k, v in registry._devices.items()}
        observation = Observation(source=DiscoverySource.MDNS, ip_addresses={'192.0.2.10'}, names={'unresolved'})
        accepted = await registry.ingest_many([observation] * 1000)
        assert accepted == []
        assert {k: v.model_dump() for k, v in registry._devices.items()} == before
        assert (await registry.stats())['ambiguous_observations'] == 1000
        accepted = await registry.ingest_many([observation, Observation(
            source=DiscoverySource.NEIGHBOR, ip_addresses={'192.0.2.99'},
            mac_addresses={'00:00:00:00:00:99'},
        )])
        assert len(accepted) == 1
        assert len(await registry.list_devices()) == 3
    asyncio.run(scenario())


def test_quick_inventory_preserves_stale_field_metadata(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from starlette.requests import Request
    from starlette.responses import Response
    from iot_discovery import app as app_module
    from iot_discovery.live_state import LiveStateStore
    async def scenario():
        state = LiveStateStore()
        await state.update('office', 'kasa-local', {'power.on': True},
                           stale_after_seconds=300,
                           observed_at=datetime.now(timezone.utc) - timedelta(seconds=600))
        async def devices():
            return [DeviceRecord(id='office')]
        monkeypatch.setattr(app_module, 'registry', SimpleNamespace(list_devices=devices))
        monkeypatch.setattr(app_module, 'live_state', state)
        monkeypatch.setattr(app_module.operator_sessions, 'verify', lambda *a, **k: SimpleNamespace(authenticated=True))
        monkeypatch.setattr(app_module, 'quick_control_blockers', lambda: [])
        monkeypatch.setattr(app_module, 'describe_quick_controls', lambda d: {'kind': 'switch', 'controls': []})
        request = Request({'type': 'http', 'scheme': 'https', 'headers': [], 'client': ('127.0.0.1', 1), 'path': '/'})
        result = await app_module.operator_quick_control_inventory(request, Response())
        device = result['devices'][0]
        assert device['state']['power.on'] is True
        assert device['state_fields']['power.on']['fresh'] is False
        assert device['state_fields']['power.on']['age_seconds'] >= 600
        assert device['state_fields']['power.on']['source'] == 'kasa-local'
    asyncio.run(scenario())


def test_conflicting_strong_keys_fail_closed():
    registry = conflicting_registry()
    with pytest.raises(AmbiguousIdentityError):
        asyncio.run(registry.ingest(Observation(
            source=DiscoverySource.MDNS, mac_addresses={'00:00:00:00:00:01'},
            service_ids={'uuid:b'},
        )))
    assert len(registry._devices) == 2


def test_incremental_index_removes_rotated_ble_address(monkeypatch):
    async def scenario():
        registry = DeviceRegistry()
        def forbidden():
            raise AssertionError('full registry reindex on ingestion')
        monkeypatch.setattr(registry, '_rebuild_indexes', forbidden)
        for address in ['70:00:00:00:00:01', '70:00:00:00:00:02']:
            await registry.ingest(Observation(
                source=DiscoverySource.BLE, ble_addresses={address},
                service_ids={'ble-fingerprint:one'}, metadata={'address_type': 'random'},
            ))
        assert 'ble:70:00:00:00:00:01' not in registry._strong_index
        assert len(registry._strong_index['ble:70:00:00:00:00:02']) == 1
        assert len(registry._devices) == 1
    asyncio.run(scenario())


def test_sqlite_work_runs_off_event_loop_and_survives_reload(tmp_path, monkeypatch):
    store = SQLiteStore(tmp_path / 'isolated.db')
    registry = DeviceRegistry(store)
    loop_thread = threading.get_ident()
    original_save, original_count = store.save_ingest, store.observation_count
    def save(*args):
        assert threading.get_ident() != loop_thread
        return original_save(*args)
    def count():
        assert threading.get_ident() != loop_thread
        return original_count()
    monkeypatch.setattr(store, 'save_ingest', save)
    monkeypatch.setattr(store, 'observation_count', count)
    async def scenario():
        record = await registry.ingest(Observation(source=DiscoverySource.NEIGHBOR, ip_addresses={'192.0.2.1'}))
        assert (await registry.stats())['observations'] == 1
        restored = DeviceRegistry(SQLiteStore(store.path))
        assert (await restored.list_devices())[0].id == record.id
    asyncio.run(scenario())


def test_scan_reports_ambiguous_sightings_separately(monkeypatch):
    from iot_discovery import app as app_module
    async def scenario():
        registry = conflicting_registry()
        monkeypatch.setattr(app_module, 'registry', registry)
        monkeypatch.setattr(app_module, 'scan_lock', asyncio.Lock())
        async def source(name, timeout):
            return [Observation(source=DiscoverySource.MDNS, ip_addresses={'192.0.2.10'})]
        async def publish(*args, **kwargs):
            pass
        monkeypatch.setattr(app_module, '_run_source', source)
        monkeypatch.setattr(app_module.events, 'publish', publish)
        result = await app_module._discover_internal(['mdns'], 0.1, 'test')
        assert result['observations'] == 1
        assert result['persisted_observations'] == 0
        assert result['ambiguous_observations'] == 1
        assert result['new_devices'] == 0
    asyncio.run(scenario())


def test_active_neighbor_claim_retires_stale_ip_owners_and_survives_reload(tmp_path):
    async def scenario():
        store = SQLiteStore(tmp_path / "ownership.db")
        registry = DeviceRegistry(store)
        stale = await registry.ingest(Observation(
            source=DiscoverySource.NEIGHBOR,
            ip_addresses={"192.0.2.10"},
            mac_addresses={"00:00:00:00:00:02"},
            metadata={"state": "STALE"},
        ))
        current = await registry.ingest(Observation(
            source=DiscoverySource.NEIGHBOR,
            ip_addresses={"192.0.2.20"},
            mac_addresses={"00:00:00:00:00:01"},
            metadata={"state": "STALE"},
        ))

        await registry.ingest(Observation(
            source=DiscoverySource.NEIGHBOR,
            ip_addresses={"192.0.2.10"},
            mac_addresses={"00:00:00:00:00:01"},
            metadata={"state": "REACHABLE"},
        ))
        devices = {item.id: item for item in await registry.list_devices()}
        assert "192.0.2.10" in devices[current.id].ip_addresses
        assert "192.0.2.10" not in devices[stale.id].ip_addresses
        assert registry._ip_index["192.0.2.10"] == {current.id}

        restored = DeviceRegistry(SQLiteStore(store.path))
        restored_devices = {item.id: item for item in await restored.list_devices()}
        assert "192.0.2.10" not in restored_devices[stale.id].ip_addresses
        # Historical identity evidence remains even after current ownership moves.
        with store._connect() as connection:
            assert connection.execute(
                "SELECT 1 FROM identity_keys WHERE identity_key=? AND device_id=?",
                ("ip:192.0.2.10", stale.id),
            ).fetchone() is not None
    asyncio.run(scenario())

def test_stale_neighbor_claim_does_not_reassign_ip():
    async def scenario():
        registry = DeviceRegistry()
        first = await registry.ingest(Observation(
            source=DiscoverySource.NEIGHBOR,
            ip_addresses={"192.0.2.10"},
            mac_addresses={"00:00:00:00:00:01"},
            metadata={"state": "STALE"},
        ))
        second = await registry.ingest(Observation(
            source=DiscoverySource.NEIGHBOR,
            ip_addresses={"192.0.2.20"},
            mac_addresses={"00:00:00:00:00:02"},
            metadata={"state": "STALE"},
        ))
        registry._devices[second.id].ip_addresses.add("192.0.2.10")
        registry._rebuild_indexes()
        await registry.ingest(Observation(
            source=DiscoverySource.NEIGHBOR,
            ip_addresses={"192.0.2.10"},
            mac_addresses={"00:00:00:00:00:01"},
            metadata={"state": "STALE"},
        ))
        assert "192.0.2.10" in registry._devices[second.id].ip_addresses
    asyncio.run(scenario())


def test_ip_only_observation_resolves_after_authoritative_reconciliation():
    async def scenario():
        registry = DeviceRegistry()
        owner = await registry.ingest(Observation(
            source=DiscoverySource.NEIGHBOR,
            ip_addresses={"192.0.2.10"},
            mac_addresses={"00:00:00:00:00:01"},
            metadata={"state": "STALE"},
        ))
        shadow = DeviceRecord(
            id="shadow", ip_addresses={"192.0.2.10"}, sources={DiscoverySource.MDNS}
        )
        registry._devices[shadow.id] = shadow
        registry._rebuild_indexes()
        await registry.ingest(Observation(
            source=DiscoverySource.NEIGHBOR,
            ip_addresses={"192.0.2.10"},
            mac_addresses={"00:00:00:00:00:01"},
            metadata={"state": "DELAY"},
        ))
        merged = await registry.ingest(Observation(
            source=DiscoverySource.MDNS,
            ip_addresses={"192.0.2.10"},
            names={"stable-service"},
        ))
        assert merged.id == owner.id
        assert len(registry._devices) == 2
    asyncio.run(scenario())


def test_new_strong_identity_on_reused_ip_does_not_merge_physical_devices():
    async def scenario():
        registry = DeviceRegistry()
        old = await registry.ingest(Observation(
            source=DiscoverySource.NEIGHBOR,
            ip_addresses={"192.0.2.10"},
            mac_addresses={"00:00:00:00:00:01"},
            metadata={"state": "STALE"},
        ))
        new = await registry.ingest(Observation(
            source=DiscoverySource.NEIGHBOR,
            ip_addresses={"192.0.2.10"},
            mac_addresses={"00:00:00:00:00:02"},
            metadata={"state": "REACHABLE"},
        ))
        assert new.id != old.id
        assert registry._devices[new.id].mac_addresses == {"00:00:00:00:00:02"}
        assert registry._devices[old.id].mac_addresses == {"00:00:00:00:00:01"}
        assert "192.0.2.10" not in registry._devices[old.id].ip_addresses
        assert registry._ip_index["192.0.2.10"] == {new.id}
    asyncio.run(scenario())


def test_new_strong_identity_can_enrich_weak_ip_only_record():
    async def scenario():
        registry = DeviceRegistry()
        weak = await registry.ingest(Observation(
            source=DiscoverySource.MDNS,
            ip_addresses={"192.0.2.10"},
            names={"weak-service"},
        ))
        enriched = await registry.ingest(Observation(
            source=DiscoverySource.NEIGHBOR,
            ip_addresses={"192.0.2.10"},
            mac_addresses={"00:00:00:00:00:02"},
            metadata={"state": "REACHABLE"},
        ))
        assert enriched.id == weak.id
        assert enriched.mac_addresses == {"00:00:00:00:00:02"}
        assert len(registry._devices) == 1
    asyncio.run(scenario())


def test_reconciled_ingest_is_atomic_on_failure(tmp_path):
    store = SQLiteStore(tmp_path / "atomic.db")
    old = DeviceRecord(
        id="old", ip_addresses={"192.0.2.10"}, mac_addresses={"00:00:00:00:00:01"}
    )
    owner = DeviceRecord(
        id="owner", ip_addresses={"192.0.2.10"}, mac_addresses={"00:00:00:00:00:02"}
    )
    seed = Observation(
        source=DiscoverySource.NEIGHBOR,
        ip_addresses={"192.0.2.10"},
        mac_addresses={"00:00:00:00:00:01"},
        metadata={"state": "STALE"},
    )
    store.save_ingest(old, seed)

    # Force the observation insert to violate the FK after reconciled rows would
    # otherwise have been written; the whole transaction must roll back.
    broken_owner = owner.model_copy(update={"id": "missing-parent"})
    with pytest.raises(Exception):
        with store._connect() as connection:
            connection.execute(
                "CREATE TRIGGER abort_observation BEFORE INSERT ON observations "
                "BEGIN SELECT RAISE(ABORT, 'forced failure'); END"
            )
        store.save_reconciled_ingest(
            broken_owner,
            Observation(
                source=DiscoverySource.NEIGHBOR,
                ip_addresses={"192.0.2.10"},
                mac_addresses={"00:00:00:00:00:02"},
                metadata={"state": "REACHABLE"},
            ),
            [old.model_copy(update={"ip_addresses": set()})],
        )
    restored = {item.id: item for item in store.load_devices()}
    assert restored["old"].ip_addresses == {"192.0.2.10"}
    assert "missing-parent" not in restored
