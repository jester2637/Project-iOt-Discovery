from iot_discovery.device_identity_integrity import device_identity_integrity_report
from iot_discovery.models import DeviceRecord, DiscoverySource, ServiceObservation


def service(name="Living TV", host="living-tv.local"):
    return ServiceObservation(
        service_type="_display._tcp.local.",
        name=name,
        host=host,
        port=3000,
    )


def codes(report):
    return {item["code"] for item in report["issues"]}


def test_clean_strong_device_report_is_ok():
    report = device_identity_integrity_report([
        DeviceRecord(
            id="tv",
            mac_addresses={"34:e6:e6:a7:4f:8c"},
            ip_addresses={"fe80::36e6:e6ff:fea7:4f8c"},
            services=[service()],
            sources={DiscoverySource.NEIGHBOR, DiscoverySource.MDNS},
        )
    ])
    assert report["ok"] is True
    assert report["issues"] == []
    assert report["summary"] == {
        "weak_mdns_only_devices": 0,
        "duplicate_mdns_service_tuples": 0,
        "foreign_eui64_addresses": 0,
    }


def test_weak_mdns_only_device_is_warning_not_error():
    report = device_identity_integrity_report([
        DeviceRecord(
            id="weak",
            services=[service()],
            sources={DiscoverySource.MDNS},
        )
    ])
    assert report["ok"] is True
    assert report["warning_count"] == 1
    assert report["error_count"] == 0
    assert codes(report) == {"weak_mdns_only_device"}


def test_duplicate_mdns_service_tuple_is_error():
    shared = service()
    report = device_identity_integrity_report([
        DeviceRecord(id="a", services=[shared], sources={DiscoverySource.MDNS}),
        DeviceRecord(id="b", services=[shared], sources={DiscoverySource.MDNS}),
    ])
    assert report["ok"] is False
    assert report["summary"]["duplicate_mdns_service_tuples"] == 1
    assert "duplicate_mdns_service_tuple" in codes(report)


def test_foreign_eui64_address_is_error_only_when_other_mac_owner_is_known():
    report = device_identity_integrity_report([
        DeviceRecord(
            id="one",
            mac_addresses={"34:e6:e6:a7:4f:8c"},
            ip_addresses={
                "fe80::36e6:e6ff:fea7:4f8c",
                "fe80::ee31:11ff:fe53:5636",
                "fe80::2211:22ff:fe33:4455",
                "fd00::1234:5678:9abc:def0",
            },
        ),
        DeviceRecord(id="two", mac_addresses={"ec:31:11:53:56:36"}),
    ])
    conflicts = [item for item in report["issues"] if item["code"] == "foreign_eui64_address"]
    assert report["ok"] is False
    assert len(conflicts) == 1
    assert conflicts[0]["address"] == "fe80::ee31:11ff:fe53:5636"
    assert conflicts[0]["owner_device_id"] == "two"
