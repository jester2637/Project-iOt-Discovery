from iot_discovery.classification import classify_device
from iot_discovery.models import DeviceRecord, ServiceObservation


def test_workstation_service_classifies_as_computer():
    device = DeviceRecord(
        id="pi",
        names={"iOt-RPi5.local"},
        services=[ServiceObservation(service_type="_workstation._tcp.local.")],
    )
    result = classify_device(device)
    assert result.category == "computer"
    assert result.confidence >= 0.9


def test_ambiguous_tplink_vendor_stays_unknown():
    device = DeviceRecord(
        id="tplink",
        vendor="TP-Link Corporation Limited",
        ip_addresses={"192.168.99.104"},
    )
    result = classify_device(device)
    assert result.category == "unknown"
    assert result.confidence == 0.0


def test_camera_capability_classifies_as_security():
    device = DeviceRecord(
        id="camera-1",
        names={"Front Porch"},
        capabilities={"camera.stream.rtsp"},
    )
    result = classify_device(device)
    assert result.category == "security"
    assert result.confidence >= 0.99
    assert "capability:camera.stream.rtsp" in result.evidence


def test_blink_camera_name_classifies_as_security():
    device = DeviceRecord(
        id="blink-mini",
        names={"Blink Mini Garage"},
    )
    result = classify_device(device)
    assert result.category == "security"
    assert result.confidence >= 0.95
