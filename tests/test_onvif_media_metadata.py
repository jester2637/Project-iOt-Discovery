from __future__ import annotations

import asyncio
from pathlib import Path

from iot_discovery.camera_credentials import camera_credential_key
from iot_discovery.models import DeviceRecord, ServiceObservation
from iot_discovery.onvif_media_metadata import discover_onvif_media_metadata


def run(coro):
    return asyncio.run(coro)


def _camera(port: int, device_id: str = "onvif-camera") -> DeviceRecord:
    return DeviceRecord(
        id=device_id,
        names={"ONVIF Camera"},
        ip_addresses={"127.0.0.1"},
        device_type="network_camera",
        category="security",
        category_confidence=0.99,
        capabilities={
            "camera.video",
            "camera.onvif",
        },
        services=[
            ServiceObservation(
                service_type="_onvif._tcp.local.",
                host="camera.local",
                port=port,
            )
        ],
    )


def _soap(body: str) -> bytes:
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


async def _read_request(reader):
    header_data = await reader.readuntil(b"\r\n\r\n")
    header_text = header_data.decode("iso-8859-1")

    content_length = 0
    for line in header_text.split("\r\n"):
        if line.lower().startswith("content-length:"):
            content_length = int(line.split(":", 1)[1].strip())
            break

    body = (
        await reader.readexactly(content_length)
        if content_length
        else b""
    )
    return header_text, body


async def _digest_onvif_server(
    *,
    media_xaddr_factory,
    stream_uri: str,
):
    captured = []

    async def handler(reader, writer):
        try:
            headers, body = await _read_request(reader)
            captured.append((headers, body))

            if "authorization: digest " not in headers.lower():
                response = (
                    "HTTP/1.1 401 Unauthorized\r\n"
                    'WWW-Authenticate: Digest realm="camera", '
                    'nonce="abcdef0123456789", algorithm=MD5, qop="auth"\r\n'
                    "Content-Length: 0\r\n"
                    "Connection: close\r\n"
                    "\r\n"
                ).encode("ascii")
                writer.write(response)
                await writer.drain()
                return

            text = body.decode("utf-8")

            if "GetCapabilities" in text:
                payload = _soap(
                    '<tds:GetCapabilitiesResponse>'
                    '<tds:Capabilities>'
                    '<tt:Media>'
                    f'<tt:XAddr>{media_xaddr_factory()}</tt:XAddr>'
                    '</tt:Media>'
                    '</tds:Capabilities>'
                    '</tds:GetCapabilitiesResponse>'
                )
            elif "GetProfiles" in text:
                payload = _soap(
                    '<trt:GetProfilesResponse>'
                    '<trt:Profiles token="profile-main">'
                    '<tt:Name>Main Stream</tt:Name>'
                    '<tt:VideoEncoderConfiguration>'
                    '<tt:Encoding>H264</tt:Encoding>'
                    '<tt:Resolution>'
                    '<tt:Width>1920</tt:Width>'
                    '<tt:Height>1080</tt:Height>'
                    '</tt:Resolution>'
                    '<tt:RateControl>'
                    '<tt:FrameRateLimit>30</tt:FrameRateLimit>'
                    '<tt:BitrateLimit>4096</tt:BitrateLimit>'
                    '</tt:RateControl>'
                    '</tt:VideoEncoderConfiguration>'
                    '</trt:Profiles>'
                    '</trt:GetProfilesResponse>'
                )
            elif "GetStreamUri" in text:
                safe_xml_uri = (
                    stream_uri
                    .replace("&", "&amp;")
                    .replace("<", "&lt;")
                    .replace(">", "&gt;")
                )
                payload = _soap(
                    '<trt:GetStreamUriResponse>'
                    '<trt:MediaUri>'
                    f'<tt:Uri>{safe_xml_uri}</tt:Uri>'
                    '</trt:MediaUri>'
                    '</trt:GetStreamUriResponse>'
                )
            else:
                payload = _soap(
                    '<s:Fault>'
                    '<s:Reason><s:Text>unexpected</s:Text></s:Reason>'
                    '</s:Fault>'
                )

            response_headers = (
                "HTTP/1.1 200 OK\r\n"
                "Content-Type: application/soap+xml; charset=utf-8\r\n"
                f"Content-Length: {len(payload)}\r\n"
                "Connection: close\r\n"
                "\r\n"
            ).encode("ascii")
            writer.write(response_headers + payload)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    return server, captured


async def _successful_metadata_flow(tmp_path: Path):
    holder = {"port": None}

    server, captured = await _digest_onvif_server(
        media_xaddr_factory=lambda: (
            f"http://127.0.0.1:{holder['port']}/onvif/media_service"
        ),
        stream_uri=(
            "rtsp://stream-user:stream-password@127.0.0.1:554/live/main"
            "?token=top-secret-token&session=secret-session"
        ),
    )

    port = server.sockets[0].getsockname()[1]
    holder["port"] = port
    device = _camera(port)

    key = camera_credential_key(device.id)
    (tmp_path / f"{key}_username").write_text(
        "synthetic-user",
        encoding="utf-8",
    )
    (tmp_path / f"{key}_password").write_text(
        "synthetic-password",
        encoding="utf-8",
    )

    try:
        result = await discover_onvif_media_metadata(
            device,
            timeout=1.5,
        )
        return result, captured
    finally:
        server.close()
        await server.wait_closed()


def test_digest_authenticated_media_metadata_is_sanitized(monkeypatch, tmp_path):
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))

    result, captured = run(_successful_metadata_flow(tmp_path))

    assert result.status == "available"
    assert result.credentials_used is True
    assert result.requests_attempted == 3
    assert result.credential_values_exposed is False
    assert result.raw_stream_credentials_exposed is False
    assert result.redirects_followed is False
    assert result.stream_setup_performed is False
    assert result.stream_fetch_performed is False
    assert result.snapshot_requested is False
    assert result.device_mutation_performed is False

    assert len(result.profiles) == 1
    profile = result.profiles[0]

    assert profile.token == "profile-main"
    assert profile.name == "Main Stream"
    assert profile.video_encoding == "H264"
    assert profile.width == 1920
    assert profile.height == 1080
    assert profile.frame_rate_limit == 30
    assert profile.bitrate_limit == 4096

    assert profile.stream_uri == "rtsp://127.0.0.1:554/live/main"
    assert profile.stream_scheme == "rtsp"
    assert profile.stream_port == 554
    assert profile.stream_path == "/live/main"
    assert profile.stream_query_parameter_names == ["session", "token"]
    assert profile.stream_target_bound is True
    assert profile.raw_uri_exposed is False

    rendered = repr(result.model_dump(mode="json"))

    for secret in (
        "synthetic-user",
        "synthetic-password",
        "stream-user",
        "stream-password",
        "top-secret-token",
        "secret-session",
    ):
        assert secret not in rendered

    authenticated = [
        (headers, body)
        for headers, body in captured
        if "authorization: digest " in headers.lower()
    ]

    assert len(authenticated) == 3

    combined_bodies = b"\n".join(body for _headers, body in authenticated)

    assert combined_bodies.count(b"<tds:GetCapabilities>") == 1
    assert combined_bodies.count(b"<trt:GetProfiles/>") == 1
    assert combined_bodies.count(b"<trt:GetStreamUri>") == 1

    assert b"GetSnapshotUri" not in combined_bodies
    assert b"SetVideo" not in combined_bodies
    assert b"SetAudio" not in combined_bodies
    assert b"SetMetadata" not in combined_bodies
    assert b"StartMulticastStreaming" not in combined_bodies
    assert b"StopMulticastStreaming" not in combined_bodies
    assert b"ContinuousMove" not in combined_bodies
    assert b"AbsoluteMove" not in combined_bodies

    for headers, _body in authenticated:
        assert "synthetic-password" not in headers


async def _metadata_with_xaddr(tmp_path: Path, xaddr_factory):
    server, captured = await _digest_onvif_server(
        media_xaddr_factory=xaddr_factory,
        stream_uri="rtsp://127.0.0.1:554/live/main",
    )
    port = server.sockets[0].getsockname()[1]
    device = _camera(port, device_id=f"camera-{port}")

    key = camera_credential_key(device.id)
    (tmp_path / f"{key}_username").write_text("user", encoding="utf-8")
    (tmp_path / f"{key}_password").write_text("password", encoding="utf-8")

    try:
        result = await discover_onvif_media_metadata(
            device,
            timeout=1.0,
        )
        return result, captured
    finally:
        server.close()
        await server.wait_closed()


def test_external_media_xaddr_is_rejected_without_followup(monkeypatch, tmp_path):
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))

    result, captured = run(
        _metadata_with_xaddr(
            tmp_path,
            lambda: "http://8.8.8.8:80/onvif/media_service",
        )
    )

    assert result.status == "unsafe_endpoint"
    assert result.credentials_used is True
    assert result.requests_attempted == 1

    authenticated = [
        item for item in captured
        if "authorization: digest " in item[0].lower()
    ]
    assert len(authenticated) == 1
    assert b"GetCapabilities" in authenticated[0][1]


def test_https_media_xaddr_requires_future_pin_support(monkeypatch, tmp_path):
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))

    result, _captured = run(
        _metadata_with_xaddr(
            tmp_path,
            lambda: "https://127.0.0.1:443/onvif/media_service",
        )
    )

    assert result.status == "unsupported_secure_endpoint"
    assert result.credentials_used is True
    assert result.requests_attempted == 1


def test_missing_credentials_prevents_network_attempt(monkeypatch):
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)

    device = _camera(9)

    result = run(
        discover_onvif_media_metadata(
            device,
            timeout=0.5,
        )
    )

    assert result.status == "credentials_not_configured"
    assert result.requests_attempted == 0
    assert result.credentials_used is False


def test_public_stream_uri_is_not_returned(monkeypatch, tmp_path):
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))

    holder = {"port": None}

    async def scenario():
        server, _captured = await _digest_onvif_server(
            media_xaddr_factory=lambda: (
                f"http://127.0.0.1:{holder['port']}/onvif/media_service"
            ),
            stream_uri="rtsp://8.8.8.8:554/live/main?token=secret",
        )
        port = server.sockets[0].getsockname()[1]
        holder["port"] = port
        device = _camera(port, device_id="external-stream-camera")

        key = camera_credential_key(device.id)
        (tmp_path / f"{key}_username").write_text("user", encoding="utf-8")
        (tmp_path / f"{key}_password").write_text("password", encoding="utf-8")

        try:
            return await discover_onvif_media_metadata(
                device,
                timeout=1.0,
            )
        finally:
            server.close()
            await server.wait_closed()

    result = run(scenario())

    assert result.status == "available"
    profile = result.profiles[0]
    assert profile.stream_target_bound is False
    assert profile.stream_uri is None
    assert profile.stream_query_parameter_names == ["token"]

    rendered = repr(result.model_dump(mode="json"))
    assert "secret" not in rendered
