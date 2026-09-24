from iot_discovery.models import DeviceRecord


def test_display_name_prefers_human_name_over_protocol_labels():
    device = DeviceRecord(
        id="device-1",
        names={"googlerpc", "V505-G9-21a84bb73f076fb4835e675df79da3d3", "Master TV"},
    )
    assert device.display_name == "Master TV"


def test_display_name_prefers_human_name_over_local_hostname():
    device = DeviceRecord(
        id="device-2",
        names={"Samsung.local", "Samsung TU7000 55 TV"},
    )
    assert device.display_name == "Samsung TU7000 55 TV"


def test_display_name_prefers_ipv4_when_no_name_exists():
    device = DeviceRecord(
        id="device-3",
        ip_addresses={"fe80::1", "192.168.1.20"},
    )
    assert device.display_name == "192.168.1.20"


def test_display_name_prefers_friendly_name_over_machine_identifier():
    device = DeviceRecord(
        id="device-4",
        names={"AC000W018187501", "SIMPLEconnect Fan M2-b71959"},
    )
    assert device.display_name == "SIMPLEconnect Fan M2-b71959"
