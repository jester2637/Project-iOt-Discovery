from iot_discovery.identity_links import find_identity_candidates, score_candidate
from iot_discovery.models import DeviceRecord


def test_samsung_ble_and_lan_are_high_confidence_candidate():
    ble = DeviceRecord(
        id="ble",
        names={"[TV] Samsung TU7000 55 TV"},
        ble_addresses={"04:b9:e3:50:a7:47"},
        category="media",
    )
    lan = DeviceRecord(
        id="lan",
        names={"Samsung TU7000 55 TV"},
        ip_addresses={"192.168.99.132"},
        mac_addresses={"04:b9:e3:50:a7:46"},
        category="media",
    )

    candidate = score_candidate(ble, lan)
    assert candidate is not None
    assert candidate.confidence >= 0.90
    assert "normalized_name_match" in candidate.evidence
    assert "adjacent_cross_transport_mac" in candidate.evidence


def test_vendor_only_is_not_enough_for_candidate_link():
    ble = DeviceRecord(
        id="ble",
        ble_addresses={"AA:BB:CC:DD:EE:10"},
        vendor="Example Vendor",
    )
    lan = DeviceRecord(
        id="lan",
        ip_addresses={"192.168.1.20"},
        mac_addresses={"11:22:33:44:55:66"},
        vendor="Example Vendor",
    )
    assert find_identity_candidates([ble, lan]) == []


def test_name_alone_does_not_cross_auto_review_threshold():
    ble = DeviceRecord(id="ble", names={"Office TV"}, ble_addresses={"AA:00:00:00:00:01"}, category="media")
    lan = DeviceRecord(id="lan", names={"Office TV"}, ip_addresses={"192.168.1.40"}, category="media")
    assert find_identity_candidates([ble, lan]) == []
