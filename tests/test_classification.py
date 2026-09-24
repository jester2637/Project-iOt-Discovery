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
