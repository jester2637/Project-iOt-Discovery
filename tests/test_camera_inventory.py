from __future__ import annotations

import asyncio

from iot_discovery import app as app_module
from iot_discovery.camera_inventory import build_camera_inventory
from iot_discovery.models import (
    DeviceRecord,
    DiscoverySource,
    Observation,
    ServiceObservation,
)
from iot_discovery.registry import DeviceRegistry


def run(coro):
    return asyncio.run(coro)


def test_mdns_and_ssdp_camera_evidence_normalizes_to_one_device():
    registry = DeviceRegistry()

    run(registry.ingest(Observation(
        source=DiscoverySource.MDNS,
        names={"Front Camera"},
        ip_addresses={"192.168.1.80"},
        device_type="network_camera",
        capabilities={"camera.video", "camera.stream.rtsp"},
        services=[
            ServiceObservation(
                service_type="_rtsp._tcp.local.",
                name="Front Camera",
                host="front-camera.local",
                port=554,
            )
        ],
    )))

    run(registry.ingest(Observation(
        source=DiscoverySource.SSDP,
        names={"Front Camera"},
        ip_addresses={"192.168.1.80"},
        service_ids={"uuid:front-camera"},
        device_type="network_camera",
        capabilities={"camera.video", "camera.upnp"},
        services=[
            ServiceObservation(
                service_type="urn:schemas-upnp-org:device:NetworkCamera:1",
                host="192.168.1.80",
            )
        ],
    )))

    devices = run(registry.list_devices())
    assert len(devices) == 1

    camera = devices[0]
    assert camera.category == "security"
    assert camera.sources == {DiscoverySource.MDNS, DiscoverySource.SSDP}
    assert "camera.stream.rtsp" in camera.capabilities
    assert "camera.upnp" in camera.capabilities

    inventory = build_camera_inventory(devices)
    assert inventory.count == 1
    assert inventory.live_feed_candidate_count == 1

    item = inventory.cameras[0]
    assert item.device_id == camera.id
    assert item.protocol_hints == ["rtsp", "upnp"]
    assert item.live_feed_candidate is True
    assert item.live_feed_verified is False
    assert item.stream_access_implemented is False
    assert item.control_supported is False
    assert item.service_hints[0].protocol == "rtsp"
    assert item.service_hints[0].port == 554


def test_blink_named_device_is_inventory_camera_without_stream_claim():
    blink = DeviceRecord(
        id="blink-mini",
        names={"Blink Mini Office"},
        vendor="Blink",
        category="security",
        category_confidence=0.95,
    )

    inventory = build_camera_inventory([blink])

    assert inventory.count == 1
    assert inventory.live_feed_candidate_count == 0
    assert inventory.cameras[0].name == "Blink Mini Office"
    assert inventory.cameras[0].protocol_hints == []
    assert inventory.cameras[0].live_feed_candidate is False
    assert inventory.cameras[0].live_feed_verified is False


def test_non_camera_security_device_is_not_in_camera_inventory():
    sensor = DeviceRecord(
        id="security-sensor",
        names={"Window Sensor"},
        category="security",
        category_confidence=0.95,
    )

    inventory = build_camera_inventory([sensor])

    assert inventory.count == 0
    assert inventory.cameras == []


def test_camera_inventory_surfaces_possible_identity_links_without_merging():
    ble = DeviceRecord(
        id="ble-camera",
        names={"Patio Camera"},
        ble_addresses={"aa:bb:cc:dd:ee:10"},
        category="security",
        category_confidence=0.95,
    )
    lan = DeviceRecord(
        id="lan-camera",
        names={"Patio Camera"},
        ip_addresses={"192.168.1.81"},
        mac_addresses={"aa:bb:cc:dd:ee:11"},
        device_type="network_camera",
        category="security",
        category_confidence=0.99,
        capabilities={"camera.video"},
    )

    inventory = build_camera_inventory([ble, lan])

    assert inventory.count == 2
    assert inventory.identity_candidate_count == 1
    assert len(inventory.possible_identity_links) == 1
    assert "adjacent_cross_transport_mac" in (
        inventory.possible_identity_links[0]["evidence"]
    )


def test_camera_inventory_route_is_read_only(monkeypatch):
    registry = DeviceRegistry()
    run(registry.ingest(Observation(
        source=DiscoverySource.MDNS,
        names={"Garage Camera"},
        ip_addresses={"192.168.1.82"},
        device_type="network_camera",
        capabilities={"camera.video", "camera.onvif"},
        services=[
            ServiceObservation(
                service_type="_onvif._tcp.local.",
                name="Garage Camera",
                host="garage-camera.local",
                port=80,
            )
        ],
    )))

    monkeypatch.setattr(app_module, "registry", registry)

    payload = run(app_module.cameras())

    assert payload["count"] == 1
    assert payload["read_only"] is True
    assert payload["live_feed_access_implemented"] is False
    assert payload["control_supported"] is False
    assert payload["device_mutation_performed"] is False
    assert payload["cameras"][0]["protocol_hints"] == ["onvif"]
