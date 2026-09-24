import asyncio

from iot_discovery import adapter_probes
from iot_discovery.adapter_probes import ProbeStatus, _upnp_locations, parse_upnp_description, probe_kasa_local, probe_upnp_av
from iot_discovery.models import DeviceRecord


SAMPLE_XML = """<?xml version='1.0'?>
<root xmlns='urn:schemas-upnp-org:device-1-0'>
  <device>
    <deviceType>urn:schemas-upnp-org:device:MediaRenderer:1</deviceType>
    <friendlyName>Test TV</friendlyName>
    <manufacturer>Example</manufacturer>
    <modelName>Model 1</modelName>
    <serviceList>
      <service>
        <serviceType>urn:schemas-upnp-org:service:RenderingControl:1</serviceType>
        <controlURL>/upnp/control/RenderingControl1</controlURL>
        <SCPDURL>/RenderingControl_1.xml</SCPDURL>
      </service>
    </serviceList>
  </device>
</root>"""


def test_parse_upnp_description_resolves_relative_urls():
    result = parse_upnp_description(SAMPLE_XML, "http://192.168.1.20:9197/dmr")
    assert result["friendly_name"] == "Test TV"
    service = result["services"][0]
    assert service["control_url"] == "http://192.168.1.20:9197/upnp/control/RenderingControl1"


def test_upnp_probe_without_location_is_unavailable():
    device = DeviceRecord(
        id="tv-1",
        names={"Test TV"},
        category="media",
        capabilities={"media.upnp_renderer"},
    )
    result = asyncio.run(probe_upnp_av(device))
    assert result.status == ProbeStatus.UNAVAILABLE
    assert result.read_only is True
    assert result.endpoint is None


def test_upnp_locations_prioritize_av_services():
    device = DeviceRecord(
        id="tv-2",
        metadata={
            "ssdp": {
                "location": "http://192.168.1.20:7678/nservice/",
                "locations": [
                    "http://192.168.1.20:7678/nservice/",
                    "http://192.168.1.20:9197/dmr",
                ],
                "service_locations": {
                    "urn:dial-multiscreen-org:service:dial:1": "http://192.168.1.20:7678/nservice/",
                    "urn:schemas-upnp-org:service:AVTransport:1": "http://192.168.1.20:9197/dmr",
                },
            }
        },
    )
    assert _upnp_locations(device)[0] == "http://192.168.1.20:9197/dmr"


class _FakeKasaProtocol:
    async def close(self):
        return None


class _FakeKasaConfig:
    def to_dict(self):
        return {
            "connection_type": {
                "device_family": "IOT.SMARTPLUGSWITCH",
                "encryption_type": "KLAP",
                "http_port": 80,
            }
        }


class _FakeKasaDevice:
    mac = "48:22:54:AA:BB:CC"
    model = "HS200"
    device_type = "DeviceType.Plug"
    config = _FakeKasaConfig()
    protocol = _FakeKasaProtocol()


def test_kasa_probe_verifies_discovery_and_mac(monkeypatch):
    async def fake_single(host, **kwargs):
        assert host == "192.168.1.44"
        return _FakeKasaDevice()

    monkeypatch.setattr(adapter_probes.Discover, "discover_single", fake_single)
    device = DeviceRecord(
        id="switch-1",
        ip_addresses={"192.168.1.44"},
        mac_addresses={"48:22:54:aa:bb:cc"},
        category="smart_home",
        device_type="smart_switch",
        capabilities={"kasa.local"},
    )
    result = asyncio.run(probe_kasa_local(device, timeout=1.0))
    assert result.status == ProbeStatus.VERIFIED
    assert result.read_only is True
    assert result.endpoint == "192.168.1.44"
    assert result.details["model"] == "HS200"
    assert result.details["state_query_attempted"] is False
    assert "identity:mac_match" in result.evidence


def test_kasa_probe_fails_closed_on_missing_mac(monkeypatch):
    class MissingMacKasaDevice(_FakeKasaDevice):
        mac = None

    async def fake_single(host, **kwargs):
        return MissingMacKasaDevice()

    monkeypatch.setattr(adapter_probes.Discover, "discover_single", fake_single)
    device = DeviceRecord(
        id="switch-2",
        ip_addresses={"192.168.1.45"},
        mac_addresses={"48:22:54:aa:bb:cc"},
        category="smart_home",
        device_type="smart_switch",
        capabilities={"kasa.local"},
    )
    result = asyncio.run(probe_kasa_local(device, timeout=1.0))
    assert result.status == ProbeStatus.UNAVAILABLE
    assert result.endpoint is None
    assert result.details["probe_attempts"][0]["mac"] is None
