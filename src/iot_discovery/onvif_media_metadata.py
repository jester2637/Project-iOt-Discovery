from __future__ import annotations

import ipaddress
from typing import Literal
from urllib.parse import parse_qsl, urlsplit, urlunsplit
import xml.etree.ElementTree as ET

import httpx
from pydantic import BaseModel, Field

from .camera_access_verification import _advertised_ports, _local_ip_addresses
from .camera_credentials import (
    CameraCredentialsNotConfigured,
    camera_credentials,
)
from .models import DeviceRecord


MediaMetadataStatus = Literal[
    "available",
    "credentials_not_configured",
    "authentication_failed",
    "unavailable",
    "invalid_response",
    "unsafe_endpoint",
    "unsupported_secure_endpoint",
]


class ONVIFMediaProfile(BaseModel):
    token: str
    name: str | None = None
    video_encoding: str | None = None
    width: int | None = None
    height: int | None = None
    frame_rate_limit: float | None = None
    bitrate_limit: int | None = None
    stream_uri: str | None = None
    stream_scheme: str | None = None
    stream_port: int | None = None
    stream_path: str | None = None
    stream_query_parameter_names: list[str] = Field(default_factory=list)
    stream_target_bound: bool = False
    raw_uri_exposed: bool = False


class ONVIFMediaMetadata(BaseModel):
    device_id: str
    name: str
    status: MediaMetadataStatus
    profiles: list[ONVIFMediaProfile] = Field(default_factory=list)
    media_service_path: str | None = None
    media_service_port: int | None = None
    requests_attempted: int = 0
    credentials_used: bool = False
    credential_values_exposed: bool = False
    raw_stream_credentials_exposed: bool = False
    redirects_followed: bool = False
    stream_setup_performed: bool = False
    stream_fetch_performed: bool = False
    snapshot_requested: bool = False
    control_supported: bool = False
    device_mutation_performed: bool = False
    error_type: str | None = None


_DEVICE_ACTION = "http://www.onvif.org/ver10/device/wsdl/GetCapabilities"
_MEDIA_GET_PROFILES_ACTION = "http://www.onvif.org/ver10/media/wsdl/GetProfiles"
_MEDIA_GET_STREAM_URI_ACTION = "http://www.onvif.org/ver10/media/wsdl/GetStreamUri"
_DEVICE_PATH = "/onvif/device_service"
_MAX_SOAP_BYTES = 256 * 1024


class _AuthenticationFailed(RuntimeError):
    pass


class _UnsafeEndpoint(RuntimeError):
    pass


class _UnsupportedSecureEndpoint(RuntimeError):
    pass


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _soap_envelope(body: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
        'xmlns:tds="http://www.onvif.org/ver10/device/wsdl" '
        'xmlns:trt="http://www.onvif.org/ver10/media/wsdl" '
        'xmlns:tt="http://www.onvif.org/ver10/schema">'
        '<s:Body>'
        f"{body}"
        '</s:Body>'
        '</s:Envelope>'
    ).encode("utf-8")


def _device_capabilities_request() -> bytes:
    return _soap_envelope(
        '<tds:GetCapabilities>'
        '<tds:Category>Media</tds:Category>'
        '</tds:GetCapabilities>'
    )


def _get_profiles_request() -> bytes:
    return _soap_envelope('<trt:GetProfiles/>')


def _get_stream_uri_request(profile_token: str) -> bytes:
    import html

    token = html.escape(profile_token, quote=True)
    return _soap_envelope(
        '<trt:GetStreamUri>'
        '<trt:StreamSetup>'
        '<tt:Stream>RTP-Unicast</tt:Stream>'
        '<tt:Transport><tt:Protocol>RTSP</tt:Protocol></tt:Transport>'
        '</trt:StreamSetup>'
        f'<trt:ProfileToken>{token}</trt:ProfileToken>'
        '</trt:GetStreamUri>'
    )


def _onvif_device_endpoints(device: DeviceRecord) -> list[tuple[str, int]]:
    ips = _local_ip_addresses(device)
    ports = _advertised_ports(device, "onvif")
    return [
        (ip_address, port)
        for ip_address in ips
        for port in ports
    ]


def _bound_http_url(
    raw_url: str,
    *,
    registry_ips: set[str],
) -> tuple[str, int, str]:
    parsed = urlsplit(raw_url)

    if parsed.scheme.lower() == "https":
        raise _UnsupportedSecureEndpoint(
            "HTTPS ONVIF service requires certificate pinning before use."
        )
    if parsed.scheme.lower() != "http":
        raise _UnsafeEndpoint("ONVIF service URL must use HTTP.")

    hostname = parsed.hostname
    if not hostname:
        raise _UnsafeEndpoint("ONVIF service URL has no host.")

    try:
        normalized_host = str(ipaddress.ip_address(hostname))
    except ValueError as exc:
        raise _UnsafeEndpoint(
            "ONVIF service URL host must be a registry-bound IP literal."
        ) from exc

    if normalized_host not in registry_ips:
        raise _UnsafeEndpoint(
            "ONVIF service URL host does not match the camera registry IP."
        )

    port = parsed.port or 80
    if port < 1 or port > 65535:
        raise _UnsafeEndpoint("ONVIF service URL has an invalid port.")

    path = parsed.path or "/"
    safe_url = urlunsplit(("http", f"{normalized_host}:{port}", path, "", ""))
    return safe_url, port, path


async def _soap_post(
    client: httpx.AsyncClient,
    url: str,
    action: str,
    body: bytes,
) -> bytes:
    async with client.stream(
        "POST",
        url,
        content=body,
        headers={
            "Content-Type": (
                'application/soap+xml; charset=utf-8; '
                f'action="{action}"'
            ),
            "User-Agent": "Project-iOt-Discovery",
        },
    ) as response:
        if response.status_code == 401:
            raise _AuthenticationFailed("ONVIF HTTP digest authentication failed.")

        if 300 <= response.status_code < 400:
            raise _UnsafeEndpoint("ONVIF redirect responses are not followed.")

        response.raise_for_status()

        content = bytearray()
        async for chunk in response.aiter_bytes():
            content.extend(chunk)
            if len(content) > _MAX_SOAP_BYTES:
                raise ValueError(
                    "ONVIF SOAP response exceeds verification limit."
                )
        return bytes(content)


def _parse_xml(payload: bytes) -> ET.Element:
    if b"<!DOCTYPE" in payload.upper() or b"<!ENTITY" in payload.upper():
        raise ValueError("ONVIF XML DTD/entity declarations are not accepted.")
    return ET.fromstring(payload)


def _first_descendant_text(root: ET.Element, local_name: str) -> str | None:
    for node in root.iter():
        if _local_name(node.tag) != local_name:
            continue
        text = (node.text or "").strip()
        if text:
            return text
    return None


def _media_xaddr(payload: bytes) -> str:
    root = _parse_xml(payload)

    for node in root.iter():
        if _local_name(node.tag) != "Media":
            continue
        for child in node.iter():
            if _local_name(child.tag) == "XAddr":
                value = (child.text or "").strip()
                if value:
                    return value

    raise ValueError("ONVIF Media XAddr is missing from GetCapabilities response.")


def _int_text(parent: ET.Element, name: str) -> int | None:
    text = _first_descendant_text(parent, name)
    if text is None:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _float_text(parent: ET.Element, name: str) -> float | None:
    text = _first_descendant_text(parent, name)
    if text is None:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_profiles(payload: bytes) -> list[ONVIFMediaProfile]:
    root = _parse_xml(payload)
    profiles: list[ONVIFMediaProfile] = []

    for node in root.iter():
        if _local_name(node.tag) not in {"Profiles", "Profile"}:
            continue

        token = str(node.attrib.get("token") or "").strip()
        if not token:
            continue

        name = _first_descendant_text(node, "Name")
        encoding = _first_descendant_text(node, "Encoding")
        width = _int_text(node, "Width")
        height = _int_text(node, "Height")
        frame_rate = _float_text(node, "FrameRateLimit")
        bitrate = _int_text(node, "BitrateLimit")

        profiles.append(
            ONVIFMediaProfile(
                token=token,
                name=name,
                video_encoding=encoding,
                width=width,
                height=height,
                frame_rate_limit=frame_rate,
                bitrate_limit=bitrate,
            )
        )

    unique: dict[str, ONVIFMediaProfile] = {}
    for profile in profiles:
        unique.setdefault(profile.token, profile)
    return list(unique.values())


def _sanitize_stream_uri(
    raw_uri: str,
    *,
    registry_ips: set[str],
) -> tuple[str | None, str | None, int | None, str | None, list[str], bool]:
    parsed = urlsplit(raw_uri)

    if parsed.scheme.lower() not in {"rtsp", "rtsps"}:
        return None, None, None, None, [], False

    hostname = parsed.hostname
    if not hostname:
        return None, parsed.scheme.lower(), None, parsed.path or "/", [], False

    try:
        normalized_host = str(ipaddress.ip_address(hostname))
    except ValueError:
        return None, parsed.scheme.lower(), parsed.port, parsed.path or "/", [], False

    target_bound = normalized_host in registry_ips
    port = parsed.port
    if port is None:
        port = 322 if parsed.scheme.lower() == "rtsps" else 554

    query_names = sorted({
        key
        for key, _value in parse_qsl(parsed.query, keep_blank_values=True)
        if key
    })

    safe_uri = None
    if target_bound:
        safe_uri = urlunsplit(
            (
                parsed.scheme.lower(),
                f"{normalized_host}:{port}",
                parsed.path or "/",
                "",
                "",
            )
        )

    return (
        safe_uri,
        parsed.scheme.lower(),
        port,
        parsed.path or "/",
        query_names,
        target_bound,
    )


def _stream_uri(payload: bytes) -> str:
    root = _parse_xml(payload)
    uri = _first_descendant_text(root, "Uri")
    if not uri:
        raise ValueError("ONVIF GetStreamUri response does not contain a URI.")
    return uri


async def discover_onvif_media_metadata(
    device: DeviceRecord,
    *,
    timeout: float = 3.0,
) -> ONVIFMediaMetadata:
    if timeout < 0.5 or timeout > 10.0:
        raise ValueError("timeout must be between 0.5 and 10.0 seconds")

    endpoints = _onvif_device_endpoints(device)
    if not endpoints:
        return ONVIFMediaMetadata(
            device_id=device.id,
            name=device.display_name,
            status="unavailable",
            error_type="missing_onvif_endpoint",
        )

    try:
        credentials = camera_credentials(device)
    except CameraCredentialsNotConfigured:
        return ONVIFMediaMetadata(
            device_id=device.id,
            name=device.display_name,
            status="credentials_not_configured",
        )

    registry_ips = set(_local_ip_addresses(device))
    ip_address, port = endpoints[0]
    device_url = f"http://{ip_address}:{port}{_DEVICE_PATH}"
    requests_attempted = 0

    auth = httpx.DigestAuth(
        credentials.username,
        credentials.password,
    )

    try:
        async with httpx.AsyncClient(
            auth=auth,
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            requests_attempted += 1
            capabilities = await _soap_post(
                client,
                device_url,
                _DEVICE_ACTION,
                _device_capabilities_request(),
            )
            raw_media_url = _media_xaddr(capabilities)
            media_url, media_port, media_path = _bound_http_url(
                raw_media_url,
                registry_ips=registry_ips,
            )

            requests_attempted += 1
            profiles_payload = await _soap_post(
                client,
                media_url,
                _MEDIA_GET_PROFILES_ACTION,
                _get_profiles_request(),
            )
            profiles = _parse_profiles(profiles_payload)

            for profile in profiles:
                requests_attempted += 1
                stream_payload = await _soap_post(
                    client,
                    media_url,
                    _MEDIA_GET_STREAM_URI_ACTION,
                    _get_stream_uri_request(profile.token),
                )
                raw_uri = _stream_uri(stream_payload)
                (
                    profile.stream_uri,
                    profile.stream_scheme,
                    profile.stream_port,
                    profile.stream_path,
                    profile.stream_query_parameter_names,
                    profile.stream_target_bound,
                ) = _sanitize_stream_uri(
                    raw_uri,
                    registry_ips=registry_ips,
                )

            return ONVIFMediaMetadata(
                device_id=device.id,
                name=device.display_name,
                status="available",
                profiles=profiles,
                media_service_path=media_path,
                media_service_port=media_port,
                requests_attempted=requests_attempted,
                credentials_used=True,
            )
    except _AuthenticationFailed as exc:
        return ONVIFMediaMetadata(
            device_id=device.id,
            name=device.display_name,
            status="authentication_failed",
            requests_attempted=requests_attempted,
            credentials_used=True,
            error_type=type(exc).__name__,
        )
    except _UnsupportedSecureEndpoint as exc:
        return ONVIFMediaMetadata(
            device_id=device.id,
            name=device.display_name,
            status="unsupported_secure_endpoint",
            requests_attempted=requests_attempted,
            credentials_used=True,
            error_type=type(exc).__name__,
        )
    except _UnsafeEndpoint as exc:
        return ONVIFMediaMetadata(
            device_id=device.id,
            name=device.display_name,
            status="unsafe_endpoint",
            requests_attempted=requests_attempted,
            credentials_used=True,
            error_type=type(exc).__name__,
        )
    except (httpx.HTTPError, ET.ParseError, ValueError) as exc:
        return ONVIFMediaMetadata(
            device_id=device.id,
            name=device.display_name,
            status="invalid_response",
            requests_attempted=requests_attempted,
            credentials_used=True,
            error_type=type(exc).__name__,
        )
