from __future__ import annotations

import asyncio
import re
from typing import Literal

from pydantic import BaseModel, Field

from .camera_access import build_camera_access_inventory
from .camera_access_verification import _advertised_ports, _local_ip_addresses
from .models import DeviceRecord


ProtocolVerificationStatus = Literal[
    "verified",
    "auth_required",
    "unreachable",
    "invalid_response",
    "skipped",
]


class CameraProtocolVerificationResult(BaseModel):
    protocol: str
    status: ProtocolVerificationStatus
    ip_address: str | None = None
    port: int | None = None
    response_code: int | None = None
    server_methods: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    error_type: str | None = None
    tcp_connection_attempted: bool = False
    protocol_request_sent: bool = False
    protocol_verified: bool = False
    auth_challenge_observed: bool = False
    credentials_used: bool = False
    media_description_requested: bool = False
    stream_setup_performed: bool = False
    stream_fetch_performed: bool = False
    device_mutation_performed: bool = False


class CameraProtocolVerification(BaseModel):
    device_id: str
    name: str
    attempted_requests: int
    verified_protocols: int
    auth_required_protocols: int
    results: list[CameraProtocolVerificationResult] = Field(default_factory=list)
    read_only: bool = True
    registry_bound_targets_only: bool = True
    advertised_ports_only: bool = True
    credentials_used: bool = False
    media_description_requested: bool = False
    stream_setup_performed: bool = False
    stream_fetch_performed: bool = False
    control_supported: bool = False
    device_mutation_performed: bool = False


_RTSP_STATUS_RE = re.compile(r"^RTSP/(?:1\.0|2\.0)\s+(\d{3})\b", re.IGNORECASE)
_HTTP_STATUS_RE = re.compile(r"^HTTP/1\.[01]\s+(\d{3})\b", re.IGNORECASE)

_ONVIF_ACTION = "http://www.onvif.org/ver10/device/wsdl/GetSystemDateAndTime"
_ONVIF_PATH = "/onvif/device_service"
_MAX_HEADER_BYTES = 16 * 1024
_MAX_BODY_BYTES = 64 * 1024


def _parse_header_block(payload: bytes) -> tuple[str, dict[str, str]]:
    text = payload.decode("iso-8859-1", errors="replace")
    lines = text.split("\r\n")
    status_line = lines[0].strip() if lines else ""
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        lowered = key.strip().lower()
        if lowered in headers:
            headers[lowered] = f"{headers[lowered]}, {value.strip()}"
        else:
            headers[lowered] = value.strip()
    return status_line, headers


async def _read_headers(reader: asyncio.StreamReader, timeout: float) -> bytes:
    payload = await asyncio.wait_for(
        reader.readuntil(b"\r\n\r\n"),
        timeout=timeout,
    )
    if len(payload) > _MAX_HEADER_BYTES:
        raise ValueError("response headers exceed verification limit")
    return payload


async def _read_http_body(
    reader: asyncio.StreamReader,
    headers: dict[str, str],
    timeout: float,
) -> bytes:
    content_length = headers.get("content-length")
    if content_length is not None:
        try:
            length = int(content_length)
        except ValueError as exc:
            raise ValueError("invalid Content-Length") from exc
        if length < 0 or length > _MAX_BODY_BYTES:
            raise ValueError("response body exceeds verification limit")
        return await asyncio.wait_for(reader.readexactly(length), timeout=timeout)

    body = await asyncio.wait_for(reader.read(_MAX_BODY_BYTES + 1), timeout=timeout)
    if len(body) > _MAX_BODY_BYTES:
        raise ValueError("response body exceeds verification limit")
    return body


async def _verify_rtsp_endpoint(
    ip_address: str,
    port: int,
    timeout: float,
) -> CameraProtocolVerificationResult:
    writer = None
    request_sent = False
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip_address, port),
            timeout=timeout,
        )
        request = (
            "OPTIONS * RTSP/1.0\r\n"
            "CSeq: 1\r\n"
            "User-Agent: Project-iOt-Discovery\r\n"
            "\r\n"
        ).encode("ascii")
        writer.write(request)
        await asyncio.wait_for(writer.drain(), timeout=timeout)
        request_sent = True

        headers_payload = await _read_headers(reader, timeout)
        status_line, headers = _parse_header_block(headers_payload)
        match = _RTSP_STATUS_RE.match(status_line)
        if match is None:
            return CameraProtocolVerificationResult(
                protocol="rtsp",
                status="invalid_response",
                ip_address=ip_address,
                port=port,
                evidence=[
                    "request:rtsp_options",
                    "response:invalid_rtsp_status_line",
                ],
                tcp_connection_attempted=True,
                protocol_request_sent=True,
            )

        response_code = int(match.group(1))
        challenge = bool(headers.get("www-authenticate"))
        methods = sorted({
            method.strip().upper()
            for method in headers.get("public", "").split(",")
            if method.strip()
        })
        auth_required = response_code == 401 or challenge
        evidence = [
            "request:rtsp_options",
            "response:rtsp_status_line",
            "request_scope:server_capabilities",
        ]
        if methods:
            evidence.append("response:public_header")
        if challenge:
            evidence.append("response:authentication_challenge")

        return CameraProtocolVerificationResult(
            protocol="rtsp",
            status="auth_required" if auth_required else "verified",
            ip_address=ip_address,
            port=port,
            response_code=response_code,
            server_methods=methods,
            evidence=evidence,
            tcp_connection_attempted=True,
            protocol_request_sent=True,
            protocol_verified=True,
            auth_challenge_observed=challenge,
        )
    except Exception as exc:
        return CameraProtocolVerificationResult(
            protocol="rtsp",
            status="unreachable",
            ip_address=ip_address,
            port=port,
            evidence=["request:rtsp_options"],
            error_type=type(exc).__name__,
            tcp_connection_attempted=True,
            protocol_request_sent=request_sent,
        )
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


def _onvif_request(ip_address: str, port: int) -> bytes:
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
        '<s:Body>'
        '<tds:GetSystemDateAndTime '
        'xmlns:tds="http://www.onvif.org/ver10/device/wsdl"/>'
        '</s:Body>'
        '</s:Envelope>'
    ).encode("utf-8")
    headers = (
        f"POST {_ONVIF_PATH} HTTP/1.1\r\n"
        f"Host: {ip_address}:{port}\r\n"
        f'Content-Type: application/soap+xml; charset=utf-8; action="{_ONVIF_ACTION}"\r\n'
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n"
        "User-Agent: Project-iOt-Discovery\r\n"
        "\r\n"
    ).encode("ascii")
    return headers + body


async def _verify_onvif_endpoint(
    ip_address: str,
    port: int,
    timeout: float,
) -> CameraProtocolVerificationResult:
    writer = None
    request_sent = False
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip_address, port),
            timeout=timeout,
        )
        writer.write(_onvif_request(ip_address, port))
        await asyncio.wait_for(writer.drain(), timeout=timeout)
        request_sent = True

        headers_payload = await _read_headers(reader, timeout)
        status_line, headers = _parse_header_block(headers_payload)
        match = _HTTP_STATUS_RE.match(status_line)
        if match is None:
            return CameraProtocolVerificationResult(
                protocol="onvif",
                status="invalid_response",
                ip_address=ip_address,
                port=port,
                evidence=[
                    "request:onvif_get_system_date_and_time",
                    "response:invalid_http_status_line",
                ],
                tcp_connection_attempted=True,
                protocol_request_sent=True,
            )

        response_code = int(match.group(1))
        challenge = bool(headers.get("www-authenticate"))
        auth_required = response_code == 401 or challenge

        body = b""
        if not auth_required:
            try:
                body = await _read_http_body(reader, headers, timeout)
            except (asyncio.IncompleteReadError, TimeoutError, ValueError):
                body = b""

        body_text = body.decode("utf-8", errors="replace")
        onvif_response = (
            "GetSystemDateAndTimeResponse" in body_text
            and "http://www.onvif.org/ver10/device/wsdl" in body_text
        )
        onvif_fault = (
            "Fault" in body_text
            and "http://www.onvif.org/" in body_text
        )
        protocol_verified = auth_required or onvif_response or onvif_fault

        evidence = [
            "request:onvif_get_system_date_and_time",
            "request_path:onvif_device_service",
            "request_access_class:pre_auth",
        ]
        if challenge:
            evidence.append("response:authentication_challenge")
        if onvif_response:
            evidence.append("response:get_system_date_and_time")
        if onvif_fault:
            evidence.append("response:onvif_soap_fault")

        if auth_required:
            status: ProtocolVerificationStatus = "auth_required"
        elif protocol_verified:
            status = "verified"
        else:
            status = "invalid_response"

        return CameraProtocolVerificationResult(
            protocol="onvif",
            status=status,
            ip_address=ip_address,
            port=port,
            response_code=response_code,
            evidence=evidence,
            tcp_connection_attempted=True,
            protocol_request_sent=True,
            protocol_verified=protocol_verified,
            auth_challenge_observed=challenge,
        )
    except Exception as exc:
        return CameraProtocolVerificationResult(
            protocol="onvif",
            status="unreachable",
            ip_address=ip_address,
            port=port,
            evidence=[
                "request:onvif_get_system_date_and_time",
                "request_path:onvif_device_service",
            ],
            error_type=type(exc).__name__,
            tcp_connection_attempted=True,
            protocol_request_sent=request_sent,
        )
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


async def verify_camera_protocols(
    device: DeviceRecord,
    *,
    timeout: float = 1.5,
) -> CameraProtocolVerification:
    if timeout < 0.2 or timeout > 5.0:
        raise ValueError("timeout must be between 0.2 and 5.0 seconds")

    inventory = build_camera_access_inventory([device])
    if not inventory.cameras:
        raise ValueError("Device is not recognized as a camera.")

    camera = inventory.cameras[0]
    local_ips = _local_ip_addresses(device)
    results: list[CameraProtocolVerificationResult] = []
    attempted = 0

    for path in camera.access_paths:
        if path.protocol not in {"rtsp", "onvif"}:
            results.append(
                CameraProtocolVerificationResult(
                    protocol=path.protocol,
                    status="skipped",
                    evidence=[
                        *path.evidence,
                        "protocol_verification_skipped:not_implemented_or_non_local",
                    ],
                )
            )
            continue

        ports = _advertised_ports(device, path.protocol)
        if not local_ips or not ports:
            reason = (
                "protocol_verification_skipped:no_registry_local_ip"
                if not local_ips
                else "protocol_verification_skipped:no_advertised_port"
            )
            results.append(
                CameraProtocolVerificationResult(
                    protocol=path.protocol,
                    status="skipped",
                    evidence=[*path.evidence, reason],
                )
            )
            continue

        for ip_address in local_ips:
            for port in ports:
                attempted += 1
                if path.protocol == "rtsp":
                    result = await _verify_rtsp_endpoint(
                        ip_address,
                        port,
                        timeout,
                    )
                else:
                    result = await _verify_onvif_endpoint(
                        ip_address,
                        port,
                        timeout,
                    )
                result.evidence.extend([
                    "target:registry_ip",
                    "port:advertised_service",
                ])
                results.append(result)

    return CameraProtocolVerification(
        device_id=device.id,
        name=camera.name,
        attempted_requests=attempted,
        verified_protocols=sum(
            item.protocol_verified
            for item in results
        ),
        auth_required_protocols=sum(
            item.status == "auth_required"
            for item in results
        ),
        results=results,
    )
