import asyncio

from iot_discovery.adapter_probes import ProbeStatus, _upnp_locations, parse_upnp_description, probe_upnp_av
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
