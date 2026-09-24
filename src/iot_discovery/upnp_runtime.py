from __future__ import annotations

from typing import Any
from xml.etree import ElementTree as ET

import httpx
from pydantic import BaseModel, Field

from .adapter_probes import probe_upnp_av
from .models import DeviceRecord
from .control_authorization import ControlAuthorization, require_control_authorization
from .commands import plan_device_command

SOAP_ENV = "http://schemas.xmlsoap.org/soap/envelope/"

READ_ONLY_ACTIONS: dict[str, set[str]] = {
    "urn:schemas-upnp-org:service:RenderingControl:1": {"GetVolume", "GetMute"},
    "urn:schemas-upnp-org:service:AVTransport:1": {
        "GetTransportInfo", "GetPositionInfo", "GetMediaInfo", "GetDeviceCapabilities"
    },
}


class UpnpActionResult(BaseModel):
    service_type: str
    action: str
    values: dict[str, str] = Field(default_factory=dict)
    error: str | None = None


class UpnpAVState(BaseModel):
    adapter_id: str = "upnp-av"
    read_only: bool = True
    verified: bool = False
    volume: int | None = None
    muted: bool | None = None
    transport_state: str | None = None
    transport_status: str | None = None
    transport_speed: str | None = None
    actions: list[UpnpActionResult] = Field(default_factory=list)


def _soap_envelope(service_type: str, action: str, arguments: dict[str, str]) -> str:
    args = "".join(f"<{name}>{value}</{name}>" for name, value in arguments.items())
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<s:Envelope xmlns:s="{SOAP_ENV}" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        f'<s:Body><u:{action} xmlns:u="{service_type}">{args}</u:{action}></s:Body>'
        '</s:Envelope>'
    )


def _response_values(xml_text: str, action: str) -> dict[str, str]:
    root = ET.fromstring(xml_text)
    suffix = f"{action}Response"
    for element in root.iter():
        if element.tag.split("}")[-1] == suffix:
            return {
                child.tag.split("}")[-1]: (child.text or "").strip()
                for child in list(element)
            }
    return {}


async def invoke_read_action(
    control_url: str,
    service_type: str,
    action: str,
    arguments: dict[str, str],
    *,
    timeout: float = 3.0,
) -> UpnpActionResult:
    allowed = READ_ONLY_ACTIONS.get(service_type, set())
    if action not in allowed:
        raise ValueError(f"UPnP action is not read-only allowlisted: {service_type}#{action}")
    headers = {
        "Content-Type": 'text/xml; charset="utf-8"',
        "SOAPACTION": f'"{service_type}#{action}"',
    }
    body = _soap_envelope(service_type, action, arguments)
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            response = await client.post(control_url, headers=headers, content=body.encode("utf-8"))
            response.raise_for_status()
        return UpnpActionResult(
            service_type=service_type,
            action=action,
            values=_response_values(response.text, action),
        )
    except Exception as exc:
        return UpnpActionResult(
            service_type=service_type,
            action=action,
            error=f"{type(exc).__name__}: {exc}",
        )


def _service_map(details: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for service in details.get("services", []):
        service_type = str(service.get("service_type") or "")
        if service_type:
            result[service_type] = service
    return result


async def read_upnp_av_state(device: DeviceRecord, timeout: float = 3.0) -> UpnpAVState:
    probe = await probe_upnp_av(device, timeout=timeout)
    state = UpnpAVState(verified=probe.status.value == "verified")
    if not state.verified:
        return state

    services = _service_map(probe.details)
    rendering = "urn:schemas-upnp-org:service:RenderingControl:1"
    transport = "urn:schemas-upnp-org:service:AVTransport:1"

    rendering_url = str(services.get(rendering, {}).get("control_url") or "")
    transport_url = str(services.get(transport, {}).get("control_url") or "")
    if rendering_url:
        volume = await invoke_read_action(
            rendering_url,
            rendering,
            "GetVolume",
            {"InstanceID": "0", "Channel": "Master"},
            timeout=timeout,
        )
        state.actions.append(volume)
        if not volume.error and volume.values.get("CurrentVolume", "").isdigit():
            state.volume = int(volume.values["CurrentVolume"])

        mute = await invoke_read_action(
            rendering_url,
            rendering,
            "GetMute",
            {"InstanceID": "0", "Channel": "Master"},
            timeout=timeout,
        )
        state.actions.append(mute)
        if not mute.error:
            raw = mute.values.get("CurrentMute", "").strip().lower()
            if raw in {"0", "1", "true", "false"}:
                state.muted = raw in {"1", "true"}

    if transport_url:
        transport_info = await invoke_read_action(
            transport_url,
            transport,
            "GetTransportInfo",
            {"InstanceID": "0"},
            timeout=timeout,
        )
        state.actions.append(transport_info)
        if not transport_info.error:
            state.transport_state = transport_info.values.get("CurrentTransportState")
            state.transport_status = transport_info.values.get("CurrentTransportStatus")
            state.transport_speed = transport_info.values.get("CurrentSpeed")

    return state


WRITE_ACTIONS: dict[str, set[str]] = {
    "urn:schemas-upnp-org:service:RenderingControl:1": {"SetVolume"},
    "urn:schemas-upnp-org:service:AVTransport:1": {"Play", "Pause", "Stop"},
}


class UpnpWriteResult(BaseModel):
    adapter_id: str = "upnp-av"
    operation: str
    executed: bool = False
    action: UpnpActionResult | None = None


def _require_matching_authorization(
    authorization: ControlAuthorization,
    device: DeviceRecord,
    operation: str,
) -> None:
    if authorization.device_id != device.id:
        raise PermissionError("Control authorization is bound to a different device.")
    if authorization.adapter_id != "upnp-av":
        raise PermissionError("Control authorization is bound to a different adapter.")
    if authorization.operation != operation:
        raise PermissionError("Control authorization is bound to a different operation.")
    require_control_authorization(authorization)


async def invoke_write_action(
    control_url: str,
    service_type: str,
    action: str,
    arguments: dict[str, str],
    *,
    authorization: ControlAuthorization,
    operation: str,
    timeout: float = 3.0,
) -> UpnpActionResult:
    allowed = WRITE_ACTIONS.get(service_type, set())
    if action not in allowed:
        raise ValueError(f"UPnP write action is not allowlisted: {service_type}#{action}")
    if authorization.adapter_id != "upnp-av" or authorization.operation != operation:
        raise PermissionError("Control authorization does not match this write action.")
    require_control_authorization(authorization)
    headers = {
        "Content-Type": 'text/xml; charset="utf-8"',
        "SOAPACTION": f'"{service_type}#{action}"',
    }
    body = _soap_envelope(service_type, action, arguments)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        response = await client.post(control_url, headers=headers, content=body.encode("utf-8"))
        response.raise_for_status()
    return UpnpActionResult(
        service_type=service_type,
        action=action,
        values=_response_values(response.text, action),
    )


async def execute_upnp_av_command(
    device: DeviceRecord,
    operation: str,
    parameters: dict[str, Any] | None = None,
    *,
    authorization: ControlAuthorization,
    timeout: float = 3.0,
) -> UpnpWriteResult:
    # Fail closed before probing: authorization is bound to device+adapter+operation.
    _require_matching_authorization(authorization, device, operation)
    plan = plan_device_command(device, operation, parameters or {})
    if plan.adapter_id != "upnp-av":
        raise ValueError("The planned command is not handled by the UPnP AV adapter")
    probe = await probe_upnp_av(device, timeout=timeout)
    if probe.status.value != "verified":
        raise RuntimeError("UPnP AV adapter is not verified for this device")

    service_type = str(plan.transport_details.get("service_type") or "")
    action = str(plan.transport_details.get("action") or "")
    arguments = {
        str(key): str(value)
        for key, value in dict(plan.transport_details.get("arguments") or {}).items()
    }
    services = _service_map(probe.details)
    control_url = str(services.get(service_type, {}).get("control_url") or "")
    if not control_url:
        raise RuntimeError(f"No UPnP control URL found for service: {service_type}")

    result = await invoke_write_action(
        control_url,
        service_type,
        action,
        arguments,
        authorization=authorization,
        operation=operation,
        timeout=timeout,
    )
    return UpnpWriteResult(
        operation=operation,
        executed=result.error is None,
        action=result,
    )
