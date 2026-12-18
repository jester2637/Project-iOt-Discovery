from iot_discovery.models import DeviceRecord
from iot_discovery.vendor_cloud_providers import (
    build_vendor_cloud_inventory,
    vendor_cloud_provider_catalog,
)


def _blink_camera() -> DeviceRecord:
    return DeviceRecord(
        id="blink-camera-1",
        names={"192.168.99.51"},
        ip_addresses={"192.168.99.51"},
        mac_addresses={"58:9a:3e:d2:e3:fb"},
        vendor="Amazon Technologies Inc.",
        device_type="network_camera",
        category="security",
        category_confidence=1.0,
        capabilities={
            "camera.video",
            "camera.provider.blink",
        },
        metadata={
            "override": {
                "name": "G8V1-GH02-2447-569U",
            },
        },
    )


def _generic_amazon_device() -> DeviceRecord:
    return DeviceRecord(
        id="amazon-device-1",
        names={"Amazon Device"},
        ip_addresses={"192.168.99.200"},
        vendor="Amazon Technologies Inc.",
        category="unknown",
    )


def test_blink_provider_is_experimental_and_closed():
    providers = vendor_cloud_provider_catalog()

    assert len(providers) == 1

    blink = providers[0]

    assert blink.provider_id == "blink"
    assert blink.maturity == "experimental"

    assert blink.candidate_inventory_implemented is True

    assert blink.provider_auth_implemented is False
    assert (
        blink.provider_account_inventory_implemented
        is False
    )

    assert (
        blink.live_view_state
        == "experimental_blocked"
    )

    assert blink.live_view_implemented is False
    assert blink.live_view_validated is False

    assert blink.execution_surface_exposed is False
    assert blink.control_supported is False
    assert blink.raw_media_exposed is False

    assert isinstance(
        blink.dependency_present,
        bool,
    )


def test_blink_camera_maps_to_vendor_cloud_candidate():
    inventory = build_vendor_cloud_inventory(
        [_blink_camera()]
    )

    assert inventory.provider_count == 1
    assert inventory.candidate_count == 1

    candidate = inventory.devices[0]

    assert candidate.device_id == "blink-camera-1"
    assert candidate.name == "G8V1-GH02-2447-569U"

    assert candidate.provider_id == "blink"
    assert candidate.protocol == "blink-cloud"

    assert (
        candidate.provider_maturity
        == "experimental"
    )

    assert (
        candidate.live_view_state
        == "experimental_blocked"
    )

    assert candidate.authentication_performed is False
    assert candidate.live_view_performed is False
    assert candidate.control_supported is False

    assert inventory.read_only is True
    assert (
        inventory.provider_authentication_performed
        is False
    )
    assert inventory.live_view_performed is False
    assert inventory.raw_media_exposed is False
    assert inventory.control_supported is False
    assert inventory.device_mutation_performed is False


def test_amazon_vendor_alone_does_not_imply_blink():
    inventory = build_vendor_cloud_inventory(
        [_generic_amazon_device()]
    )

    assert inventory.candidate_count == 0
    assert inventory.devices == []


def test_inventory_does_not_create_local_rtsp_claim():
    inventory = build_vendor_cloud_inventory(
        [_blink_camera()]
    )

    candidate = inventory.devices[0]

    assert (
        candidate.local_standard_advertised
        is False
    )


def test_explicit_blink_provider_marker_survives_non_blink_name():
    device = _blink_camera()

    assert "blink" not in device.display_name.lower()
    assert "blink" not in (device.vendor or "").lower()

    inventory = build_vendor_cloud_inventory(
        [device]
    )

    assert inventory.candidate_count == 1

    candidate = inventory.devices[0]

    assert candidate.provider_id == "blink"
    assert candidate.protocol == "blink-cloud"
    assert (
        candidate.live_view_state
        == "experimental_blocked"
    )
