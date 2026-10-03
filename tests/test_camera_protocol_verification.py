from __future__ import annotations

import asyncio

import pytest

from iot_discovery.camera_protocol_verification import verify_camera_protocols
from iot_discovery.models import DeviceRecord, ServiceObservation


def run(coro):
    return asyncio.run(coro)


def _camera(protocol: str, ip_address: str, port: int) -> DeviceRecord:
    service_type = {
        "rtsp": "_rtsp._tcp.local.",
        "onvif": "_onvif._tcp.local.",
    }[protocol]
    capability = {
        "rtsp": "camera.stream.rtsp",
        "onvif": "camera.onvif",
    }[protocol]
    return DeviceRecord(
        id=f"{protocol}-camera",
        names={f"{protocol.upper()} Camera"},
        ip_addresses={ip_address},
        device_type="network_camera",
        category="security",
        category_confidence=0.99,
        capabilities={"camera.video", capability},
        services=[
            ServiceObservation(
                service_type=service_type,
                host=f"{protocol}-camera.local",
                port=port,
            )
        ],
    )


async def _rtsp_exchange(response: bytes):
    received = bytearray()
    closed = asyncio.Event()

    async def handler(reader, writer):
        try:
            request = await reader.readuntil(b"\r\n\r\n")
            received.extend(request)
            writer.write(response)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()
            closed.set()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        result = await verify_camera_protocols(
            _camera("rtsp", "127.0.0.1", port),
            timeout=1.0,
        )
        await asyncio.wait_for(closed.wait(), timeout=1.0)
        return result, bytes(received)
    finally:
        server.close()
        await server.wait_closed()


def test_rtsp_options_verifies_protocol_without_media_request():
    response = (
        b"RTSP/1.0 200 OK\r\n"
        b"CSeq: 1\r\n"
        b"Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN\r\n"
        b"\r\n"
    )
    result, request = run(_rtsp_exchange(response))

    assert result.attempted_requests == 1
    assert result.verified_protocols == 1
    assert result.auth_required_protocols == 0

    text = request.decode("ascii")
    assert text.startswith("OPTIONS * RTSP/1.0\r\n")
    assert "CSeq: 1\r\n" in text
    assert "Authorization:" not in text
    assert "DESCRIBE " not in text
    assert "SETUP " not in text
    assert "PLAY " not in text

    item = result.results[0]
    assert item.status == "verified"
    assert item.protocol_verified is True
    assert item.response_code == 200
    assert item.server_methods == [
        "DESCRIBE",
        "OPTIONS",
        "PLAY",
        "SETUP",
        "TEARDOWN",
    ]
    assert item.credentials_used is False
    assert item.media_description_requested is False
    assert item.stream_setup_performed is False
    assert item.stream_fetch_performed is False


def test_rtsp_auth_challenge_is_observed_without_credentials():
    response = (
        b"RTSP/1.0 401 Unauthorized\r\n"
        b"CSeq: 1\r\n"
        b'WWW-Authenticate: Digest realm="camera"\r\n'
        b"\r\n"
    )
    result, request = run(_rtsp_exchange(response))

    assert b"Authorization:" not in request

    item = result.results[0]
    assert item.status == "auth_required"
    assert item.protocol_verified is True
    assert item.auth_challenge_observed is True
    assert item.credentials_used is False


async def _onvif_exchange(status_line: str, body: bytes, extra_headers: list[str] | None = None):
    received_headers = bytearray()
    received_body = bytearray()
    closed = asyncio.Event()

    async def handler(reader, writer):
        try:
            header_data = await reader.readuntil(b"\r\n\r\n")
            received_headers.extend(header_data)

            header_text = header_data.decode("iso-8859-1")
            content_length = 0
            for line in header_text.split("\r\n"):
                if line.lower().startswith("content-length:"):
                    content_length = int(line.split(":", 1)[1].strip())
                    break

            if content_length:
                received_body.extend(
                    await reader.readexactly(content_length)
                )

            headers = [
                status_line,
                "Content-Type: application/soap+xml; charset=utf-8",
                f"Content-Length: {len(body)}",
                *(extra_headers or []),
                "Connection: close",
                "",
                "",
            ]
            writer.write("\r\n".join(headers).encode("ascii") + body)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()
            closed.set()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        result = await verify_camera_protocols(
            _camera("onvif", "127.0.0.1", port),
            timeout=1.0,
        )
        await asyncio.wait_for(closed.wait(), timeout=1.0)
        return result, bytes(received_headers), bytes(received_body)
    finally:
        server.close()
        await server.wait_closed()


def test_onvif_pre_auth_time_request_verifies_without_credentials():
    body = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
        b'<s:Body>'
        b'<tds:GetSystemDateAndTimeResponse '
        b'xmlns:tds="http://www.onvif.org/ver10/device/wsdl"/>'
        b'</s:Body></s:Envelope>'
    )
    result, headers, request_body = run(
        _onvif_exchange("HTTP/1.1 200 OK", body)
    )

    header_text = headers.decode("iso-8859-1")
    body_text = request_body.decode("utf-8")

    assert header_text.startswith(
        "POST /onvif/device_service HTTP/1.1\r\n"
    )
    assert "Authorization:" not in header_text
    assert "GetSystemDateAndTime" in body_text
    assert "GetProfiles" not in body_text
    assert "GetStreamUri" not in body_text

    item = result.results[0]
    assert item.status == "verified"
    assert item.protocol_verified is True
    assert item.response_code == 200
    assert item.credentials_used is False
    assert item.media_description_requested is False
    assert item.stream_setup_performed is False
    assert item.stream_fetch_performed is False


def test_onvif_auth_challenge_is_observed_without_retry():
    result, headers, _body = run(
        _onvif_exchange(
            "HTTP/1.1 401 Unauthorized",
            b"",
            ['WWW-Authenticate: Digest realm="camera"'],
        )
    )

    assert b"Authorization:" not in headers

    item = result.results[0]
    assert item.status == "auth_required"
    assert item.protocol_verified is True
    assert item.auth_challenge_observed is True
    assert item.credentials_used is False


def test_blink_is_skipped_without_protocol_request():
    blink = DeviceRecord(
        id="blink",
        names={"Blink Outdoor 4"},
        vendor="Blink",
        category="security",
        category_confidence=0.95,
    )

    result = run(verify_camera_protocols(blink, timeout=0.2))

    assert result.attempted_requests == 0
    assert result.verified_protocols == 0
    assert result.results[0].protocol == "blink-cloud"
    assert result.results[0].status == "skipped"
    assert result.results[0].protocol_request_sent is False
    assert result.results[0].credentials_used is False


def test_public_ip_is_skipped_before_protocol_request():
    camera = _camera("rtsp", "8.8.8.8", 554)

    result = run(verify_camera_protocols(camera, timeout=0.2))

    assert result.attempted_requests == 0
    assert result.results[0].status == "skipped"
    assert (
        "protocol_verification_skipped:no_registry_local_ip"
        in result.results[0].evidence
    )


@pytest.mark.parametrize("timeout", [0.1, 5.1])
def test_timeout_bounds_fail_closed(timeout):
    with pytest.raises(ValueError, match="timeout must be between"):
        run(
            verify_camera_protocols(
                _camera("rtsp", "127.0.0.1", 554),
                timeout=timeout,
            )
        )
