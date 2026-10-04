from __future__ import annotations

import asyncio

from iot_discovery import app as app_module
from iot_discovery.camera_access import build_camera_access_inventory
from iot_discovery.models import (
    DeviceRecord,
    DiscoverySource,
    Observation,
    ServiceObservation,
)
from iot_discovery.registry import DeviceRegistry


def run(coro):
    return asyncio.run(coro)


def test_local_rtsp_onvif_camera_builds_unverified_standard_paths():
    camera = DeviceRecord(
        id="camera-local",
        names={"Front Camera"},
        vendor="Reolink",
        model="RLC-810A",
        category="security",
        category_confidence=0.99,
        device_type="network_camera",
        capabilities={
            "camera.video",
            "camera.stream.rtsp",
            "camera.onvif",
        },
        services=[
            ServiceObservation(
                service_type="_rtsp._tcp.local.",
                host="front-camera.local",
                port=554,
            ),
            ServiceObservation(
                service_type="_onvif._tcp.local.",
                host="front-camera.local",
                port=80,
            ),
        ],
    )

    inventory = build_camera_access_inventory([camera])

    assert inventory.count == 1
    assert inventory.local_standard_candidate_count == 1
    assert inventory.vendor_integration_candidate_count == 0
    assert inventory.unknown_access_count == 0

    item = inventory.cameras[0]
    assert item.local_standard_advertised is True
    assert item.vendor_integration_candidate is False
    assert item.live_feed_candidate is True
    assert item.live_feed_verified is False
    assert item.verification_performed is False
    assert item.credentials_used is False
    assert item.stream_fetch_performed is False

    paths = {path.protocol: path for path in item.access_paths}
    assert paths["rtsp"].access_kind == "local_standard"
    assert paths["rtsp"].role == "live_stream"
    assert paths["rtsp"].advertised is True
    assert paths["rtsp"].verified is False
    assert paths["rtsp"].probe_performed is False
    assert paths["rtsp"].stream_fetch_performed is False

    assert paths["onvif"].access_kind == "local_standard"
    assert paths["onvif"].role == "capability_discovery"


def test_blink_camera_uses_vendor_cloud_candidate_without_local_claim():
    blink = DeviceRecord(
        id="blink-mini",
        names={"Blink Mini Office"},
        vendor="Blink",
        category="security",
        category_confidence=0.95,
    )

    inventory = build_camera_access_inventory([blink])

    assert inventory.count == 1
    assert inventory.local_standard_candidate_count == 0
    assert inventory.vendor_integration_candidate_count == 1
    assert inventory.unknown_access_count == 0

    item = inventory.cameras[0]
    assert item.local_standard_advertised is False
    assert item.vendor_integration_candidate is True
    assert item.live_feed_candidate is True
    assert item.live_feed_verified is False
    assert item.verification_performed is False
    assert item.credentials_used is False
    assert item.stream_fetch_performed is False

    assert len(item.access_paths) == 1
    path = item.access_paths[0]
    assert path.access_kind == "vendor_cloud"
    assert path.protocol == "blink-cloud"
    assert path.provider == "blink"
    assert path.role == "live_stream"
    assert path.advertised is False
    assert path.credentials_required is True
    assert path.verified is False
    assert path.probe_performed is False
    assert path.stream_fetch_performed is False


def test_axis_service_is_vendor_local_not_generic_standard():
    camera = DeviceRecord(
        id="axis-camera",
        names={"Loading Dock Camera"},
        vendor="Axis",
        category="security",
        category_confidence=0.99,
        device_type="network_camera",
        capabilities={"camera.video", "camera.axis"},
        services=[
            ServiceObservation(
                service_type="_axis-video._tcp.local.",
                host="axis-camera.local",
                port=80,
            )
        ],
    )

    inventory = build_camera_access_inventory([camera])

    item = inventory.cameras[0]
    assert item.local_standard_advertised is False
    assert item.vendor_integration_candidate is True

    path = item.access_paths[0]
    assert path.access_kind == "vendor_local"
    assert path.protocol == "axis"
    assert path.provider == "axis"
    assert path.role == "capability_discovery"


def test_camera_without_protocol_or_vendor_profile_stays_unknown():
    camera = DeviceRecord(
        id="unknown-camera",
        names={"Garage Camera"},
        category="security",
        category_confidence=0.95,
    )

    inventory = build_camera_access_inventory([camera])

    assert inventory.count == 1
    assert inventory.unknown_access_count == 1

    item = inventory.cameras[0]
    assert item.live_feed_candidate is False
    assert len(item.access_paths) == 1
    assert item.access_paths[0].access_kind == "unknown"
    assert item.access_paths[0].protocol == "unknown"


def test_rest_camera_access_capabilities_is_read_only(monkeypatch):
    registry = DeviceRegistry()

    run(registry.ingest(Observation(
        source=DiscoverySource.MDNS,
        names={"Patio Camera"},
        ip_addresses={"192.168.1.91"},
        device_type="network_camera",
        capabilities={"camera.video", "camera.stream.rtsp"},
        services=[
            ServiceObservation(
                service_type="_rtsp._tcp.local.",
                host="patio-camera.local",
                port=554,
            )
        ],
    )))

    monkeypatch.setattr(app_module, "registry", registry)

    payload = run(app_module.camera_access_capabilities())

    assert payload["count"] == 1
    assert payload["read_only"] is True
    assert payload["active_probe_implemented"] is True
    assert payload["protocol_verification_implemented"] is True
    assert payload["credential_broker_implemented"] is True
    assert payload["media_metadata_discovery_implemented"] is True
    assert payload["sdp_metadata_discovery_implemented"] is True
    assert payload["stream_backend_readiness_implemented"] is True
    assert payload["stream_engine_implemented"] is True
    assert payload["stream_execution_gate_implemented"] is True
    assert payload["bounded_stream_execution_implemented"] is True
    assert payload["camera_playback_surface_exposed"] is True
    assert payload["credentials_used"] is False
    assert payload["stream_fetch_implemented"] is True
    assert payload["control_supported"] is False
    assert payload["device_mutation_performed"] is False

    camera = payload["cameras"][0]
    assert camera["verification_performed"] is False
    assert camera["credentials_used"] is False
    assert camera["stream_fetch_performed"] is False
