from __future__ import annotations

import asyncio

from iot_discovery.camera_credentials import CameraCredentialMaterial
from iot_discovery.models import DeviceRecord
from iot_discovery.onvif_media_metadata import (
    ONVIFMediaMetadata,
    ONVIFMediaProfile,
)
from iot_discovery import rtsp_sdp_metadata as module
from iot_discovery.rtsp_sdp_metadata import (
    _bound_rtsp_uri,
    _describe_profile,
    _digest_authorization,
    _parse_sdp,
    _UnsupportedSecureStream,
    _UnsafeRTSPEndpoint,
    RTSPProfileDescription,
    SDPTrack,
    discover_rtsp_sdp_metadata,
)


def run(coro):
    return asyncio.run(coro)


async def _digest_rtsp_exchange(sdp: bytes):
    captured: list[bytes] = []
    connection_count = 0

    async def handler(reader, writer):
        nonlocal connection_count
        connection_count += 1
        try:
            request = await reader.readuntil(b"\r\n\r\n")
            captured.append(request)

            if b"Authorization: Digest " not in request:
                response = (
                    b"RTSP/1.0 401 Unauthorized\r\n"
                    b"CSeq: 1\r\n"
                    b'WWW-Authenticate: Digest realm="camera", '
                    b'nonce="abcdef0123456789", algorithm=MD5, qop="auth"\r\n'
                    b"Content-Length: 0\r\n"
                    b"\r\n"
                )
            else:
                response = (
                    b"RTSP/1.0 200 OK\r\n"
                    b"CSeq: 2\r\n"
                    b"Content-Type: application/sdp\r\n"
                    + f"Content-Length: {len(sdp)}\r\n".encode("ascii")
                    + b"\r\n"
                    + sdp
                )

            writer.write(response)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    credentials = CameraCredentialMaterial(
        device_id="camera",
        credential_key="camera_test",
        username="camera-user",
        password="camera-password-never-send",
    )

    try:
        result = await _describe_profile(
            profile_token="main",
            profile_name="Main",
            stream_uri=f"rtsp://127.0.0.1:{port}/live/main",
            registry_ips={"127.0.0.1"},
            credentials=credentials,
            timeout=1.0,
        )
        return result, captured, connection_count
    finally:
        server.close()
        await server.wait_closed()


def test_digest_describe_returns_sanitized_track_metadata_only():
    sdp = (
        b"v=0\r\n"
        b"o=- 0 0 IN IP4 127.0.0.1\r\n"
        b"s=Synthetic Camera\r\n"
        b"t=0 0\r\n"
        b"a=control:rtsp://session-user:session-password@127.0.0.1/live/main"
        b"?session=secret-session\r\n"
        b"m=video 0 RTP/AVP 96\r\n"
        b"a=rtpmap:96 H264/90000\r\n"
        b"a=fmtp:96 packetization-mode=1;profile-level-id=640029;"
        b"sprop-parameter-sets=secret-codec-value\r\n"
        b"a=control:trackID=1?token=secret-video-token\r\n"
        b"m=audio 0 RTP/AVP 96\r\n"
        b"a=rtpmap:96 OPUS/48000/2\r\n"
        b"a=fmtp:96 useinbandfec=1;stereo=1\r\n"
        b"a=control:trackID=2?token=secret-audio-token\r\n"
    )

    result, captured, connection_count = run(_digest_rtsp_exchange(sdp))

    assert connection_count == 2
    assert result.status == "available"
    assert result.rtsp_credentials_used is True
    assert result.digest_auth_used is True
    assert result.username_transmitted_in_digest is True
    assert result.raw_authorization_header_exposed is False
    assert result.raw_sdp_exposed is False
    assert result.setup_performed is False
    assert result.play_performed is False
    assert result.media_packets_received is False
    assert result.stream_fetch_performed is False

    first = captured[0].decode("utf-8")
    second = captured[1].decode("utf-8")

    assert first.startswith("DESCRIBE rtsp://127.0.0.1:")
    assert "Authorization:" not in first

    assert second.startswith("DESCRIBE rtsp://127.0.0.1:")
    assert "Authorization: Digest " in second
    assert 'username="camera-user"' in second
    assert "camera-password-never-send" not in second

    for forbidden in (
        "SETUP ",
        "PLAY ",
        "Transport:",
        "TEARDOWN ",
        "RECORD ",
    ):
        assert forbidden not in first
        assert forbidden not in second

    assert result.session_name == "Synthetic Camera"
    assert result.session_control_path == "/live/main"
    assert result.session_control_query_parameter_names == ["session"]

    assert len(result.tracks) == 2

    video = result.tracks[0]
    assert video.media == "video"
    assert video.codec == "H264"
    assert video.clock_rate == 90000
    assert video.channels is None
    assert video.control_path == "trackID=1"
    assert video.control_query_parameter_names == ["token"]
    assert video.fmtp_parameter_names == [
        "packetization-mode",
        "profile-level-id",
        "sprop-parameter-sets",
    ]

    audio = result.tracks[1]
    assert audio.media == "audio"
    assert audio.codec == "OPUS"
    assert audio.clock_rate == 48000
    assert audio.channels == 2
    assert audio.control_path == "trackID=2"
    assert audio.control_query_parameter_names == ["token"]
    assert audio.fmtp_parameter_names == ["stereo", "useinbandfec"]

    rendered = repr(result.model_dump(mode="json"))

    for secret in (
        "camera-password-never-send",
        "session-user",
        "session-password",
        "secret-session",
        "secret-video-token",
        "secret-audio-token",
        "secret-codec-value",
    ):
        assert secret not in rendered


async def _basic_only_exchange():
    captured = []

    async def handler(reader, writer):
        try:
            request = await reader.readuntil(b"\r\n\r\n")
            captured.append(request)
            writer.write(
                b"RTSP/1.0 401 Unauthorized\r\n"
                b"CSeq: 1\r\n"
                b'WWW-Authenticate: Basic realm="camera"\r\n'
                b"Content-Length: 0\r\n"
                b"\r\n"
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    credentials = CameraCredentialMaterial(
        device_id="camera",
        credential_key="camera_test",
        username="user",
        password="password",
    )

    try:
        result = await _describe_profile(
            profile_token="main",
            profile_name="Main",
            stream_uri=f"rtsp://127.0.0.1:{port}/live",
            registry_ips={"127.0.0.1"},
            credentials=credentials,
            timeout=1.0,
        )
        return result, captured
    finally:
        server.close()
        await server.wait_closed()


def test_basic_only_auth_is_refused_without_sending_credentials():
    result, captured = run(_basic_only_exchange())

    assert len(captured) == 1
    assert result.status == "unsupported_auth_scheme"
    assert result.rtsp_credentials_used is False
    assert result.digest_auth_used is False

    request = captured[0].decode("utf-8")
    assert "Authorization:" not in request
    assert "password" not in request


def test_rtsp_target_must_stay_registry_bound():
    try:
        _bound_rtsp_uri(
            "rtsp://8.8.8.8:554/live",
            registry_ips={"192.168.1.10"},
        )
    except _UnsafeRTSPEndpoint:
        pass
    else:
        raise AssertionError("External RTSP target was accepted")


def test_rtsps_requires_future_certificate_pinning():
    try:
        _bound_rtsp_uri(
            "rtsps://192.168.1.10/live",
            registry_ips={"192.168.1.10"},
        )
    except _UnsupportedSecureStream:
        pass
    else:
        raise AssertionError("Unpinned RTSPS target was accepted")


def test_embedded_rtsp_credentials_are_rejected():
    try:
        _bound_rtsp_uri(
            "rtsp://user:password@192.168.1.10/live",
            registry_ips={"192.168.1.10"},
        )
    except _UnsafeRTSPEndpoint:
        pass
    else:
        raise AssertionError("Embedded RTSP credentials were accepted")


def test_absolute_off_device_sdp_control_target_is_not_exposed():
    sdp = (
        b"v=0\r\n"
        b"s=Camera\r\n"
        b"t=0 0\r\n"
        b"m=video 0 RTP/AVP 96\r\n"
        b"a=rtpmap:96 H264/90000\r\n"
        b"a=control:rtsp://8.8.8.8:554/evil?token=secret\r\n"
    )

    _name, _session, _query, tracks = _parse_sdp(
        sdp,
        registry_ips={"192.168.1.10"},
    )

    assert len(tracks) == 1
    assert tracks[0].control_path is None
    assert tracks[0].control_target_bound is False
    assert tracks[0].control_query_parameter_names == ["token"]

    rendered = repr(tracks[0].model_dump(mode="json"))
    assert "secret" not in rendered


def test_aggregate_handoff_from_onvif_metadata_is_read_only(monkeypatch):
    device = DeviceRecord(
        id="camera-aggregate",
        names={"Aggregate Camera"},
        ip_addresses={"192.168.1.10"},
        device_type="network_camera",
        category="security",
        category_confidence=0.99,
        capabilities={"camera.video", "camera.onvif"},
    )

    async def fake_onvif(_device, *, timeout):
        assert _device.id == device.id
        assert timeout == 2.0
        return ONVIFMediaMetadata(
            device_id=device.id,
            name=device.display_name,
            status="available",
            credentials_used=True,
            profiles=[
                ONVIFMediaProfile(
                    token="main",
                    name="Main",
                    stream_uri="rtsp://192.168.1.10:554/live/main",
                    stream_scheme="rtsp",
                    stream_port=554,
                    stream_path="/live/main",
                    stream_target_bound=True,
                )
            ],
        )

    async def fake_describe(**kwargs):
        assert kwargs["profile_token"] == "main"
        assert kwargs["stream_uri"] == "rtsp://192.168.1.10:554/live/main"
        assert kwargs["registry_ips"] == {"192.168.1.10"}
        return RTSPProfileDescription(
            profile_token="main",
            profile_name="Main",
            status="available",
            stream_path="/live/main",
            stream_port=554,
            session_name="Camera",
            tracks=[
                SDPTrack(
                    media="video",
                    codec="H264",
                    clock_rate=90000,
                    control_path="trackID=1",
                )
            ],
            rtsp_credentials_used=True,
            digest_auth_used=True,
            username_transmitted_in_digest=True,
        )

    monkeypatch.setattr(
        module,
        "discover_onvif_media_metadata",
        fake_onvif,
    )
    monkeypatch.setattr(
        module,
        "_describe_profile",
        fake_describe,
    )
    monkeypatch.setattr(
        module,
        "camera_credentials",
        lambda _device: CameraCredentialMaterial(
            device_id=_device.id,
            credential_key="camera_test",
            username="user",
            password="password",
        ),
    )

    result = run(
        discover_rtsp_sdp_metadata(
            device,
            timeout=2.0,
        )
    )

    assert result.status == "available"
    assert result.onvif_credentials_used is True
    assert result.rtsp_credentials_used is True
    assert result.raw_credential_values_exposed is False
    assert result.raw_authorization_header_exposed is False
    assert result.raw_sdp_exposed is False
    assert result.rtsp_setup_performed is False
    assert result.rtsp_play_performed is False
    assert result.media_packets_received is False
    assert result.stream_fetch_performed is False
    assert result.control_supported is False
    assert result.device_mutation_performed is False
    assert len(result.profiles) == 1
    assert result.profiles[0].tracks[0].codec == "H264"


def test_digest_md5_known_response_vector(monkeypatch):
    credentials = CameraCredentialMaterial(
        device_id="camera",
        credential_key="camera_test",
        username="Mufasa",
        password="Circle Of Life",
    )

    monkeypatch.setattr(
        module.secrets,
        "token_hex",
        lambda _size: "0a4f113b",
    )

    header = _digest_authorization(
        credentials,
        method="GET",
        request_uri="/dir/index.html",
        challenge={
            "realm": "testrealm@host.com",
            "nonce": "dcd98b7102dd2f0e8b11d0f600bfb0c093",
            "algorithm": "MD5",
            "qop": "auth",
        },
    )

    assert 'username="Mufasa"' in header
    assert 'realm="testrealm@host.com"' in header
    assert 'uri="/dir/index.html"' in header
    assert 'response="6629fae49393a05397450978507c4ef1"' in header
    assert 'cnonce="0a4f113b"' in header
    assert "nc=00000001" in header
    assert "qop=auth" in header
    assert "Circle Of Life" not in header
