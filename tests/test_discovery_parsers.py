from iot_discovery.discovery.neighbors import parse_entries
from iot_discovery.discovery.ssdp import parse_packet
from iot_discovery.models import DiscoverySource


def test_neighbor_parser_ignores_failed_entries():
    observations = parse_entries([
        {"dst": "192.168.1.10", "dev": "wlan0", "lladdr": "AA:BB:CC:DD:EE:01", "state": ["STALE"]},
        {"dst": "192.168.1.11", "dev": "wlan0", "state": "FAILED"},
    ])
    assert len(observations) == 1
    assert observations[0].source == DiscoverySource.NEIGHBOR
    assert observations[0].mac_addresses == {"AA:BB:CC:DD:EE:01"}


def test_ssdp_parser_extracts_identity_and_friendly_name():
    payload = (
        "HTTP/1.1 200 OK\r\n"
        "ST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n"
        "USN: uuid:abc-123::urn:schemas-upnp-org:device:MediaRenderer:1\r\n"
        "LOCATION: http://192.168.1.50:8008/ssdp/device-desc.xml\r\n"
        "SERVER: Samsung-Linux/4.1 UPnP/1.0\r\n"
        "X-FRIENDLY-NAME: U2Ftc3VuZyBUVTcwMDAgNTUgVFY=\r\n\r\n"
    ).encode()
    observation = parse_packet(payload, "192.168.1.50")
    assert observation is not None
    assert observation.ip_addresses == {"192.168.1.50"}
    assert observation.service_ids == {"uuid:abc-123"}
    assert observation.names == {"Samsung TU7000 55 TV"}
    assert observation.vendor == "Samsung"
    assert observation.device_type == "media_player"
    assert "media.upnp_renderer" in observation.capabilities
    assert observation.services[0].host == "192.168.1.50"


def test_ssdp_parser_rejects_non_response_packets():
    assert parse_packet(b"NOTIFY * HTTP/1.1\r\n\r\n", "192.168.1.2") is None


def test_ssdp_parser_recognizes_network_camera_signature():
    payload = (
        "HTTP/1.1 200 OK\r\n"
        "ST: urn:schemas-upnp-org:device:NetworkCamera:1\r\n"
        "USN: uuid:camera-123::urn:schemas-upnp-org:device:NetworkCamera:1\r\n"
        "LOCATION: http://192.168.1.80:80/device.xml\r\n"
        "SERVER: Reolink UPnP/1.0\r\n\r\n"
    ).encode()
    observation = parse_packet(payload, "192.168.1.80")
    assert observation is not None
    assert observation.device_type == "network_camera"
    assert "camera.video" in observation.capabilities
    assert "camera.upnp" in observation.capabilities
    assert observation.service_ids == {"uuid:camera-123"}
