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


def test_rtsp_camera_fingerprint_marks_live_video_candidate():
    result = _fingerprint("_rtsp._tcp.local.", {
        "manufacturer": "Reolink",
        "model": "RLC-810A",
        "serial": "CAM123",
    })
    assert result["vendor"] == "Reolink"
    assert result["model"] == "RLC-810A"
    assert result["device_type"] == "network_camera"
    assert "camera.video" in result["capabilities"]
    assert "camera.stream.rtsp" in result["capabilities"]
    assert result["service_ids"] == {"camera:cam123"}


def test_onvif_camera_fingerprint_is_read_only_discovery_evidence():
    result = _fingerprint("_onvif._tcp.local.", {
        "manufacturer": "Axis",
        "model": "M2035-LE",
    })
    assert result["device_type"] == "network_camera"
    assert "camera.video" in result["capabilities"]
    assert "camera.onvif" in result["capabilities"]


def test_display_service_promotes_physical_mac_identity():
    result = _fingerprint("_display._tcp.local.", {
        "mac": "EC:31:11:53:56:36",
        "p2pMAC": "EE:31:11:53:56:36",
        "dev_name": "MiracastR2Sink",
    })
    assert result["mac_addresses"] == {"ec:31:11:53:56:36"}
    assert "ee:31:11:53:56:36" not in result["mac_addresses"]


def test_display_service_rejects_malformed_mac_identity():
    result = _fingerprint("_display._tcp.local.", {"mac": "not-a-mac"})
    assert result["mac_addresses"] == set()


def test_workstation_instance_promotes_valid_nonzero_mac():
    result = _fingerprint(
        "_workstation._tcp.local.",
        {},
        "iOt-RPi5 [2c:cf:67:4c:5e:28]",
    )
    assert result["mac_addresses"] == {"2c:cf:67:4c:5e:28"}


def test_workstation_instance_ignores_zero_or_malformed_mac():
    zero = _fingerprint(
        "_workstation._tcp.local.",
        {},
        "iOt-RPi5 [00:00:00:00:00:00]",
    )
    malformed = _fingerprint(
        "_workstation._tcp.local.",
        {},
        "iOt-RPi5 [not-a-mac]",
    )
    assert zero["mac_addresses"] == set()
    assert malformed["mac_addresses"] == set()
