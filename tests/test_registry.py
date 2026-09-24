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
