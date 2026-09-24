import asyncio

import pytest

from iot_discovery.adapter_probes import AdapterProbeResult, ProbeStatus
from iot_discovery.models import DeviceRecord
from iot_discovery.control_authorization import ControlAuthorization
from iot_discovery import upnp_runtime


def test_mutating_action_is_rejected_before_network_io():
    with pytest.raises(ValueError, match="not read-only allowlisted"):
        asyncio.run(upnp_runtime.invoke_read_action(
            "http://192.0.2.1/control",
            "urn:schemas-upnp-org:service:RenderingControl:1",
            "SetVolume",
            {"InstanceID": "0", "Channel": "Master", "DesiredVolume": "20"},
        ))


def test_soap_response_parser_extracts_values():
    xml = """<s:Envelope xmlns:s='http://schemas.xmlsoap.org/soap/envelope/'>
    <s:Body><u:GetVolumeResponse xmlns:u='urn:schemas-upnp-org:service:RenderingControl:1'>
    <CurrentVolume>17</CurrentVolume></u:GetVolumeResponse></s:Body></s:Envelope>"""
    assert upnp_runtime._response_values(xml, "GetVolume") == {"CurrentVolume": "17"}

def test_read_state_uses_only_read_actions(monkeypatch):
    device = DeviceRecord(id="tv-1", names={"TV"}, capabilities={"media.upnp_renderer"})
    details = {
        "services": [
            {
                "service_type": "urn:schemas-upnp-org:service:RenderingControl:1",
                "control_url": "http://tv/render",
            },
            {
                "service_type": "urn:schemas-upnp-org:service:AVTransport:1",
                "control_url": "http://tv/transport",
            },
        ]
    }

    async def fake_probe(*args, **kwargs):
        return AdapterProbeResult(
            adapter_id="upnp-av", status=ProbeStatus.VERIFIED, details=details
        )

    calls = []
    async def fake_action(url, service_type, action, arguments, **kwargs):
        calls.append(action)
        values = {
            "GetVolume": {"CurrentVolume": "23"},
            "GetMute": {"CurrentMute": "0"},
            "GetTransportInfo": {
                "CurrentTransportState": "STOPPED",
                "CurrentTransportStatus": "OK",
                "CurrentSpeed": "1",
            },
        }[action]
        return upnp_runtime.UpnpActionResult(
            service_type=service_type, action=action, values=values
        )

    monkeypatch.setattr(upnp_runtime, "probe_upnp_av", fake_probe)
    monkeypatch.setattr(upnp_runtime, "invoke_read_action", fake_action)

    state = asyncio.run(upnp_runtime.read_upnp_av_state(device))
    assert state.verified is True
    assert state.volume == 23
    assert state.muted is False
    assert state.transport_state == "STOPPED"
    assert calls == ["GetVolume", "GetMute", "GetTransportInfo"]


def auth(device_id="tv-1", operation="media.set_volume", allowed=True):
    return ControlAuthorization(
        device_id=device_id,
        adapter_id="upnp-av",
        operation=operation,
        allowed=allowed,
        token_configured=True,
        token_valid=allowed,
        policy_enabled=True,
        device_allowed=True,
        adapter_allowed=True,
        operation_allowed=True,
        reasons=[] if allowed else ["denied"],
    )


def test_write_executor_fails_closed_before_probe(monkeypatch):
    device = DeviceRecord(id="tv-1", names={"TV"}, capabilities={"media.upnp_renderer"})
    called = False

    async def forbidden_probe(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("probe must not run when authorization is denied")

    monkeypatch.setattr(upnp_runtime, "probe_upnp_av", forbidden_probe)
    with pytest.raises(PermissionError, match="denied"):
        asyncio.run(upnp_runtime.execute_upnp_av_command(
            device, "media.set_volume", {"volume": 15}, authorization=auth(allowed=False)
        ))
    assert called is False


def test_write_action_allowlist_rejects_unapproved_action():
    with pytest.raises(ValueError, match="not allowlisted"):
        asyncio.run(upnp_runtime.invoke_write_action(
            "http://192.0.2.1/control",
            "urn:schemas-upnp-org:service:RenderingControl:1",
            "SetMute",
            {"InstanceID": "0", "Channel": "Master", "DesiredMute": "1"},
            authorization=auth(),
            operation="media.set_volume",
        ))


def test_write_executor_rejects_authorization_bound_to_other_device(monkeypatch):
    device = DeviceRecord(id="tv-1", names={"TV"}, capabilities={"media.upnp_renderer"})
    with pytest.raises(PermissionError, match="different device"):
        asyncio.run(upnp_runtime.execute_upnp_av_command(
            device, "media.set_volume", {"volume": 15}, authorization=auth(device_id="tv-2")
        ))


def test_write_executor_dispatches_only_after_scoped_authorization(monkeypatch):
    device = DeviceRecord(id="tv-1", names={"TV"}, capabilities={"media.upnp_renderer"})
    details = {"services": [{
        "service_type": "urn:schemas-upnp-org:service:RenderingControl:1",
        "control_url": "http://tv/render",
    }]}

    async def fake_probe(*args, **kwargs):
        return AdapterProbeResult(
            adapter_id="upnp-av", status=ProbeStatus.VERIFIED, details=details
        )

    calls = []
    async def fake_write(url, service_type, action, arguments, **kwargs):
        calls.append((url, service_type, action, arguments, kwargs["authorization"]))
        return upnp_runtime.UpnpActionResult(service_type=service_type, action=action)

    monkeypatch.setattr(upnp_runtime, "probe_upnp_av", fake_probe)
    monkeypatch.setattr(upnp_runtime, "invoke_write_action", fake_write)
    decision = auth()
    result = asyncio.run(upnp_runtime.execute_upnp_av_command(
        device, "media.set_volume", {"volume": 15}, authorization=decision
    ))
    assert result.executed is True
    assert calls[0][2] == "SetVolume"
    assert calls[0][3]["DesiredVolume"] == "15"
    assert calls[0][4] is decision
