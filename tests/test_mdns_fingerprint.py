from iot_discovery.discovery.mdns import _fingerprint


def test_airplay_fingerprint_extracts_identity_and_model():
    result = _fingerprint("_airplay._tcp.local.", {
        "manufacturer": "Samsung",
        "model": "UTU7000_KA",
        "deviceid": "04:B9:E3:F9:00:76",
    })
    assert result["vendor"] == "Samsung"
    assert result["model"] == "UTU7000_KA"
    assert result["device_type"] == "media_player"
    assert result["service_ids"] == {"airplay:04:b9:e3:f9:00:76"}
    assert "media.airplay" in result["capabilities"]


def test_firetv_fingerprint_extracts_friendly_name_and_mac():
    result = _fingerprint("_amzn-wplay._tcp.local.", {
        "n": "Brandon's Fire TV",
        "u": "ABC123",
        "c": "A0:D2:B1:4A:12:2A",
    })
    assert result["vendor"] == "Amazon"
    assert result["names"] == {"Brandon's Fire TV"}
    assert result["mac_addresses"] == set()
    assert result["service_ids"] == {"firetv:abc123"}


def test_thread_domain_is_not_used_as_friendly_name():
    result = _fingerprint("_meshcop._udp.local.", {
        "dn": "DefaultDomain",
        "vn": "SmartThings",
        "mn": "Hub",
    })
    assert result["names"] == set()
    assert result["vendor"] == "SmartThings"
    assert result["model"] == "Hub"
    assert result["device_type"] == "thread_border_router"


def test_raop_protocol_version_is_not_vendor():
    result = _fingerprint("_raop._tcp.local.", {
        "vn": "65537",
        "am": "AudioAccessory1,1",
    })
    assert result["vendor"] is None
    assert result["model"] == "AudioAccessory1,1"


def test_meshcop_vendor_name_is_service_specific():
    result = _fingerprint("_meshcop._udp.local.", {"vn": "SmartThings", "mn": "Hub"})
    assert result["vendor"] == "SmartThings"
