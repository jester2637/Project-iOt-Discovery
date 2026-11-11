import asyncio

from iot_discovery.models import DiscoverySource, Observation, ServiceObservation
from iot_discovery.registry import DeviceRegistry


def run(coro):
    return asyncio.run(coro)


def test_same_ip_merges_cross_protocol_observations():
    registry = DeviceRegistry()
    run(registry.ingest(Observation(
        source=DiscoverySource.NEIGHBOR,
        ip_addresses={"192.168.1.20"},
        mac_addresses={"AA:BB:CC:DD:EE:FF"},
    )))
    run(registry.ingest(Observation(
        source=DiscoverySource.MDNS,
        names={"living-room-tv"},
        ip_addresses={"192.168.1.20"},
        services=[ServiceObservation(service_type="_airplay._tcp.local.", port=7000)],
    )))

    devices = run(registry.list_devices())
    assert len(devices) == 1
    assert devices[0].names == {"living-room-tv"}
    assert devices[0].mac_addresses == {"aa:bb:cc:dd:ee:ff"}
    assert devices[0].sources == {DiscoverySource.NEIGHBOR, DiscoverySource.MDNS}


def test_service_id_survives_ip_change():
    registry = DeviceRegistry()
    run(registry.ingest(Observation(
        source=DiscoverySource.SSDP,
        ip_addresses={"192.168.1.20"},
        service_ids={"uuid:device-123"},
    )))
    run(registry.ingest(Observation(
        source=DiscoverySource.SSDP,
        ip_addresses={"192.168.1.99"},
        service_ids={"uuid:device-123"},
    )))

    devices = run(registry.list_devices())
    assert len(devices) == 1
    assert devices[0].ip_addresses == {"192.168.1.20", "192.168.1.99"}
    assert devices[0].confidence == 0.95


def test_names_alone_do_not_merge_devices():
    registry = DeviceRegistry()
    run(registry.ingest(Observation(source=DiscoverySource.MDNS, names={"camera"})))
    run(registry.ingest(Observation(source=DiscoverySource.BLE, names={"camera"})))
    assert len(run(registry.list_devices())) == 2


def test_ssdp_metadata_preserves_locations_by_service():
    registry = DeviceRegistry()
    run(registry.ingest(Observation(
        source=DiscoverySource.SSDP,
        ip_addresses={"192.168.1.20"},
        service_ids={"uuid:tv"},
        metadata={"st": "urn:schemas-upnp-org:service:AVTransport:1", "location": "http://192.168.1.20:9197/dmr"},
    )))
    run(registry.ingest(Observation(
        source=DiscoverySource.SSDP,
        ip_addresses={"192.168.1.20"},
        service_ids={"uuid:tv"},
        metadata={"st": "urn:dial-multiscreen-org:service:dial:1", "location": "http://192.168.1.20:7678/nservice/"},
    )))
    device = run(registry.list_devices())[0]
    ssdp = device.metadata["ssdp"]
    assert set(ssdp["locations"]) == {
        "http://192.168.1.20:9197/dmr",
        "http://192.168.1.20:7678/nservice/",
    }
    assert ssdp["service_locations"]["urn:schemas-upnp-org:service:AVTransport:1"] == "http://192.168.1.20:9197/dmr"


def mdns_service(name="Living Room TV", host="living-room-tv.local", service_type="_display._tcp.local."):
    return ServiceObservation(
        service_type=service_type,
        name=name,
        host=host,
        port=3000,
    )


def test_mdns_service_tuple_continuity_survives_ip_change():
    registry = DeviceRegistry()
    first = run(registry.ingest(Observation(
        source=DiscoverySource.MDNS,
        ip_addresses={"192.0.2.10"},
        services=[mdns_service()],
    )))
    second = run(registry.ingest(Observation(
        source=DiscoverySource.MDNS,
        ip_addresses={"192.0.2.20"},
        services=[mdns_service()],
    )))
    assert second.id == first.id
    assert len(run(registry.list_devices())) == 1
    assert second.ip_addresses == {"192.0.2.10", "192.0.2.20"}


def test_mdns_service_tuple_continuity_survives_restart(tmp_path):
    from iot_discovery.persistence import SQLiteStore
    store = SQLiteStore(tmp_path / "mdns-continuity.db")
    first_registry = DeviceRegistry(store)
    first = run(first_registry.ingest(Observation(
        source=DiscoverySource.MDNS,
        ip_addresses={"192.0.2.10"},
        services=[mdns_service()],
    )))
    restored = DeviceRegistry(SQLiteStore(store.path))
    second = run(restored.ingest(Observation(
        source=DiscoverySource.MDNS,
        ip_addresses={"192.0.2.20"},
        services=[mdns_service()],
    )))
    assert second.id == first.id
    assert len(run(restored.list_devices())) == 1


def test_mdns_continuity_prefers_one_strong_anchor_amid_weak_colliders():
    from iot_discovery.models import DeviceRecord
    registry = DeviceRegistry()
    service = mdns_service()
    registry._devices["strong"] = DeviceRecord(
        id="strong",
        ip_addresses={"192.0.2.10"},
        mac_addresses={"00:00:00:00:00:01"},
        services=[service],
    )
    for device_id in ("weak-a", "weak-b"):
        registry._devices[device_id] = DeviceRecord(
            id=device_id,
            ip_addresses={"192.0.2.10"},
            services=[service],
            sources={DiscoverySource.MDNS},
        )
    registry._rebuild_indexes()
    accepted = run(registry.ingest(Observation(
        source=DiscoverySource.MDNS,
        ip_addresses={"192.0.2.10"},
        names={"fresh-name"},
        services=[service],
    )))
    assert accepted.id == "strong"
    assert "fresh-name" in registry._devices["strong"].names
    assert len(run(registry.list_devices())) == 3
    assert run(registry.stats())["ambiguous_observations"] == 0


def test_mdns_continuity_multiple_strong_anchors_fail_closed():
    from iot_discovery.models import DeviceRecord
    from iot_discovery.registry import AmbiguousIdentityError
    import pytest
    registry = DeviceRegistry()
    service = mdns_service()
    for index in (1, 2):
        registry._devices[f"strong-{index}"] = DeviceRecord(
            id=f"strong-{index}",
            mac_addresses={f"00:00:00:00:00:0{index}"},
            services=[service],
        )
    registry._rebuild_indexes()
    with pytest.raises(AmbiguousIdentityError, match="mDNS continuity"):
        run(registry.ingest(Observation(
            source=DiscoverySource.MDNS,
            services=[service],
        )))
    assert len(run(registry.list_devices())) == 2


def test_mdns_continuity_does_not_override_unique_ip_owner():
    from iot_discovery.models import DeviceRecord
    registry = DeviceRegistry()
    service = mdns_service()
    registry._devices["ip-owner"] = DeviceRecord(
        id="ip-owner",
        ip_addresses={"192.0.2.10"},
        mac_addresses={"00:00:00:00:00:01"},
    )
    registry._devices["continuity-owner"] = DeviceRecord(
        id="continuity-owner",
        ip_addresses={"192.0.2.20"},
        mac_addresses={"00:00:00:00:00:02"},
        services=[service],
    )
    registry._rebuild_indexes()
    accepted = run(registry.ingest(Observation(
        source=DiscoverySource.MDNS,
        ip_addresses={"192.0.2.10"},
        services=[service],
    )))
    assert accepted.id == "ip-owner"


def test_foreign_eui64_address_is_pruned_only_with_unique_other_mac_owner():
    from iot_discovery.models import DeviceRecord
    registry = DeviceRegistry()
    own_mac = "34:e6:e6:a7:4f:8c"
    other_mac = "ec:31:11:53:56:36"
    own_eui64 = "fe80::36e6:e6ff:fea7:4f8c"
    foreign_eui64 = "fe80::ee31:11ff:fe53:5636"
    unknown_eui64 = "fe80::2211:22ff:fe33:4455"
    privacy = "fd00::1234:5678:9abc:def0"
    registry._devices["target"] = DeviceRecord(
        id="target",
        ip_addresses={own_eui64, foreign_eui64, unknown_eui64, privacy},
        mac_addresses={own_mac},
    )
    registry._devices["other"] = DeviceRecord(id="other", mac_addresses={other_mac})
    registry._rebuild_indexes()

    accepted = run(registry.ingest(Observation(
        source=DiscoverySource.NEIGHBOR,
        ip_addresses={"192.0.2.10"},
        mac_addresses={own_mac},
        metadata={"state":"REACHABLE"},
    )))
    assert accepted.id == "target"
    assert foreign_eui64 not in accepted.ip_addresses
    assert own_eui64 in accepted.ip_addresses
    assert unknown_eui64 in accepted.ip_addresses
    assert privacy in accepted.ip_addresses
    assert "target" not in registry._ip_index.get(foreign_eui64,set())


def test_foreign_eui64_cleanup_persists_but_historical_identity_key_remains(tmp_path):
    from iot_discovery.models import DeviceRecord
    from iot_discovery.persistence import SQLiteStore
    store = SQLiteStore(tmp_path / "eui64-cleanup.db")
    own_mac = "34:e6:e6:a7:4f:8c"
    other_mac = "ec:31:11:53:56:36"
    foreign_eui64 = "fe80::ee31:11ff:fe53:5636"

    target = DeviceRecord(
        id="target",
        ip_addresses={foreign_eui64},
        mac_addresses={own_mac},
        sources={DiscoverySource.NEIGHBOR},
    )
    other = DeviceRecord(id="other",mac_addresses={other_mac},sources={DiscoverySource.NEIGHBOR})
    store.save_device_record(target)
    store.save_device_record(other)
    with store._connect() as connection:
        connection.execute(
            "INSERT INTO identity_keys(identity_key,kind,device_id,first_seen,last_seen) VALUES(?,?,?,?,?)",
            (f"ip:{foreign_eui64}","ip","target","2026-01-01","2026-01-02"),
        )

    registry = DeviceRegistry(store)
    accepted = run(registry.ingest(Observation(
        source=DiscoverySource.NEIGHBOR,
        ip_addresses={"192.0.2.10"},
        mac_addresses={own_mac},
        metadata={"state":"REACHABLE"},
    )))
    assert foreign_eui64 not in accepted.ip_addresses

    restored = DeviceRegistry(SQLiteStore(store.path))
    restored_target = next(item for item in run(restored.list_devices()) if item.id=="target")
    assert foreign_eui64 not in restored_target.ip_addresses
    with store._connect() as connection:
        assert connection.execute(
            "SELECT 1 FROM identity_keys WHERE identity_key=? AND device_id=?",
            (f"ip:{foreign_eui64}","target"),
        ).fetchone() is not None
