from __future__ import annotations

from iot_discovery.camera_credentials import CameraCredentialMaterial
from iot_discovery.camera_stream_authorization import (
    build_stream_execution_intent,
)
from iot_discovery.camera_stream_engine import CameraSessionSnapshot
from iot_discovery.camera_stream_execution import (
    build_camera_stream_session_spec,
    execute_bounded_camera_stream,
)
from iot_discovery.models import DeviceRecord
from iot_discovery.rtsp_sdp_metadata import (
    RTSPProfileDescription,
    SDPTrack,
)


def _device(*ips: str) -> DeviceRecord:
    return DeviceRecord(
        id="camera-1",
        names={"Camera"},
        ip_addresses=set(ips or ("192.168.1.10",)),
        device_type="network_camera",
        category="security",
        category_confidence=0.99,
        capabilities={"camera.video", "camera.onvif"},
    )


def _profile() -> RTSPProfileDescription:
    return RTSPProfileDescription(
        profile_token="main",
        profile_name="Main",
        status="available",
        stream_path="/live/main",
        stream_port=554,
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
    )


def _credentials() -> CameraCredentialMaterial:
    return CameraCredentialMaterial(
        device_id="camera-1",
        credential_key="camera_test",
        username="synthetic-user",
        password="synthetic-secret",
    )


def test_build_session_spec_uses_single_registry_bound_host():
    device = _device("192.168.1.10")
    profile = _profile()
    intent = build_stream_execution_intent(
        device,
        profile,
    )

    spec = build_camera_stream_session_spec(
        device,
        profile,
        intent,
        latency_ms=175,
    )

    assert spec.profile_token == "main"
    assert spec.codec == "H264"
    assert spec.stream_uri == "rtsp://192.168.1.10:554/live/main"
    assert spec.stream_path == "/live/main"
    assert spec.stream_port == 554
    assert spec.latency_ms == 175
    assert spec.digest_auth_verified is True
    assert not hasattr(spec, "username")
    assert not hasattr(spec, "password")

    rendered = repr(spec)

    assert "synthetic-user" not in rendered
    assert "synthetic-secret" not in rendered


def test_build_session_spec_brackets_ipv6_host():
    device = _device("fd00::10")
    profile = _profile()
    intent = build_stream_execution_intent(
        device,
        profile,
    )

    spec = build_camera_stream_session_spec(
        device,
        profile,
        intent,
        latency_ms=150,
    )

    assert spec.stream_uri == "rtsp://[fd00::10]:554/live/main"


def test_build_session_spec_rejects_ambiguous_registry_ips():
    device = _device(
        "192.168.1.10",
        "192.168.1.11",
    )
    profile = _profile()
    intent = build_stream_execution_intent(
        device,
        profile,
    )

    try:
        build_camera_stream_session_spec(
            device,
            profile,
            intent,
            latency_ms=150,
        )
    except ValueError as exc:
        assert "exactly one" in str(exc)
    else:
        raise AssertionError(
            "Ambiguous camera IP set was accepted"
        )


class _ProgressSession:
    def __init__(self, spec, *, username, password):
        assert username == "synthetic-user"
        assert password == "synthetic-secret"
        self.spec = spec
        self.state = "prepared"
        self.buffers = 0
        self.closed = False

    def start(self):
        self.state = "playing"

    def snapshot(self):
        if self.state == "playing":
            self.buffers += 1

        return CameraSessionSnapshot(
            state=self.state,
            profile_token=self.spec.profile_token,
            codec=self.spec.codec,
            stream_path=self.spec.stream_path,
            stream_port=self.spec.stream_port,
            latency_ms=self.spec.latency_ms,
            tcp_only=True,
            media_buffers_received=self.buffers,
            media_bytes_received=self.buffers * 1024,
            credentials_configured=not self.closed,
        )

    def close(self):
        self.state = "closed"
        self.closed = True


class _NoMediaSession(_ProgressSession):
    def snapshot(self):
        return CameraSessionSnapshot(
            state=self.state,
            profile_token=self.spec.profile_token,
            codec=self.spec.codec,
            stream_path=self.spec.stream_path,
            stream_port=self.spec.stream_port,
            latency_ms=self.spec.latency_ms,
            tcp_only=True,
            media_buffers_received=0,
            media_bytes_received=0,
            credentials_configured=not self.closed,
        )


def _spec():
    device = _device("192.168.1.10")
    profile = _profile()
    intent = build_stream_execution_intent(
        device,
        profile,
    )
    return build_camera_stream_session_spec(
        device,
        profile,
        intent,
        latency_ms=150,
    )


def test_bounded_execution_stops_after_target_buffers():
    result = execute_bounded_camera_stream(
        _spec(),
        device_id="camera-1",
        credentials=_credentials(),
        target_media_buffers=3,
        max_seconds=3.0,
        session_factory=_ProgressSession,
        sleep=lambda _seconds: None,
    )

    assert result.status == "media_observed"
    assert result.media_buffers_received >= 3
    assert result.media_bytes_received >= 3072
    assert result.playback_performed is True
    assert result.stream_fetch_performed is True
    assert result.bounded_execution is True
    assert result.session_closed is True
    assert result.session_credentials_cleared is True
    assert result.raw_media_exposed is False
    assert result.credentials_exposed is False
    assert result.control_supported is False
    assert result.device_mutation_performed is False


def test_bounded_execution_times_out_and_still_closes():
    ticks = iter([
        0.0,
        0.1,
        0.4,
        0.8,
        1.1,
        1.2,
    ])

    result = execute_bounded_camera_stream(
        _spec(),
        device_id="camera-1",
        credentials=_credentials(),
        target_media_buffers=3,
        max_seconds=1.0,
        session_factory=_NoMediaSession,
        clock=lambda: next(ticks),
        sleep=lambda _seconds: None,
    )

    assert result.status == "timeout"
    assert result.media_buffers_received == 0
    assert result.media_bytes_received == 0
    assert result.playback_performed is True
    assert result.stream_fetch_performed is False
    assert result.session_closed is True
    assert result.session_credentials_cleared is True


class _FailStartSession(_ProgressSession):
    closed_after_failure = False

    def start(self):
        raise RuntimeError("synthetic start failure")

    def close(self):
        self.state = "closed"
        self.closed = True
        type(self).closed_after_failure = True


def test_start_failure_still_closes_session():
    _FailStartSession.closed_after_failure = False

    try:
        execute_bounded_camera_stream(
            _spec(),
            device_id="camera-1",
            credentials=_credentials(),
            target_media_buffers=3,
            max_seconds=1.0,
            session_factory=_FailStartSession,
            sleep=lambda _seconds: None,
        )
    except RuntimeError as exc:
        assert "synthetic start failure" in str(exc)
    else:
        raise AssertionError(
            "Synthetic start failure did not propagate"
        )

    assert _FailStartSession.closed_after_failure is True
