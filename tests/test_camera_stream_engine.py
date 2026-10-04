from __future__ import annotations

from types import SimpleNamespace

import pytest

from iot_discovery import camera_stream_engine as module
from iot_discovery.camera_stream_engine import (
    CameraStreamSessionSpec,
    GStreamerCameraSession,
    StreamProfileUnsupported,
    _configure_appsink,
    _configure_queue,
    _configure_rtspsrc,
    _validate_session_spec,
    current_stream_engine_status,
)
from iot_discovery.camera_stream_readiness import GStreamerBackendStatus


class RecordingElement:
    def __init__(self, optional_properties=()):
        self.values = {}
        self.optional_properties = set(optional_properties)

    def set_property(self, name, value):
        self.values[name] = value

    def find_property(self, name):
        return object() if name in self.optional_properties else None


def _spec(**overrides):
    values = {
        "profile_token": "main",
        "codec": "H264",
        "stream_uri": "rtsp://192.168.1.10:554/live/main",
        "stream_path": "/live/main",
        "stream_port": 554,
        "username": "synthetic-user",
        "password": "synthetic-secret",
        "digest_auth_verified": True,
        "latency_ms": 150,
    }
    values.update(overrides)
    return CameraStreamSessionSpec(**values)


def test_session_spec_repr_redacts_credentials():
    representation = repr(_spec())

    assert "synthetic-user" not in representation
    assert "synthetic-secret" not in representation
    assert "username=<redacted>" in representation
    assert "password=<redacted>" in representation


def test_session_spec_accepts_sanitized_rtsp_profile():
    _validate_session_spec(_spec())


@pytest.mark.parametrize(
    "uri",
    [
        "http://192.168.1.10/live/main",
        "rtsps://192.168.1.10/live/main",
        "rtsp://u:s@192.168.1.10/live/main",
        "rtsp://192.168.1.10/live/main?token=x",
        "rtsp://192.168.1.10/live/main#fragment",
    ],
)
def test_session_spec_rejects_unsafe_uri_forms(uri):
    with pytest.raises(StreamProfileUnsupported):
        _validate_session_spec(_spec(stream_uri=uri))


def test_session_spec_rejects_path_mismatch():
    with pytest.raises(StreamProfileUnsupported):
        _validate_session_spec(
            _spec(
                stream_uri="rtsp://192.168.1.10:554/other",
            )
        )


def test_session_spec_rejects_port_mismatch():
    with pytest.raises(StreamProfileUnsupported):
        _validate_session_spec(
            _spec(
                stream_uri="rtsp://192.168.1.10:8554/live/main",
            )
        )


def test_rtspsrc_configuration_uses_properties_not_cli():
    source = RecordingElement(
        optional_properties={
            "drop-on-latency",
            "tcp-timeout",
        }
    )

    fake_rtsp = SimpleNamespace(
        RTSPLowerTrans=SimpleNamespace(TCP=4)
    )

    spec = _spec()

    _configure_rtspsrc(
        source,
        fake_rtsp,
        spec,
        username=spec.username,
        password=spec.password,
    )

    assert source.values["location"] == spec.stream_uri
    assert source.values["user-id"] == spec.username
    assert source.values["user-pw"] == spec.password
    assert source.values["protocols"] == 4
    assert source.values["latency"] == 150
    assert source.values["drop-on-latency"] is True
    assert source.values["tcp-timeout"] == 5_000_000
    assert source.values["user-agent"] == "Project-iOt-Discovery"


def test_queue_is_bounded_and_leaky():
    queue = RecordingElement(optional_properties={"leaky"})

    _configure_queue(queue)

    assert queue.values["max-size-buffers"] == 2
    assert queue.values["max-size-bytes"] == 0
    assert queue.values["max-size-time"] == 0
    assert queue.values["leaky"] == 2


def test_appsink_is_bounded_and_drops_when_full():
    sink = RecordingElement(optional_properties={"drop"})

    _configure_appsink(
        sink,
        emit_signals=True,
    )

    assert sink.values["emit-signals"] is True
    assert sink.values["max-buffers"] == 1
    assert sink.values["drop"] is True
    assert sink.values["sync"] is False
    assert sink.values["wait-on-eos"] is False


def test_engine_status_is_fail_closed_without_safe_backend(monkeypatch):
    monkeypatch.setattr(
        module,
        "current_gstreamer_backend_status",
        lambda: GStreamerBackendStatus(
            rtspsrc_available=True,
            safe_in_memory_credentials_supported=False,
            cli_backend_detected=True,
        ),
    )

    result = current_stream_engine_status()

    assert result.backend_ready is False
    assert result.camera_playback_surface_exposed is False
    assert result.camera_playback_performed is False
    assert result.stream_fetch_performed is False


def test_engine_status_reports_required_elements(monkeypatch):
    monkeypatch.setattr(
        module,
        "current_gstreamer_backend_status",
        lambda: GStreamerBackendStatus(
            rtspsrc_available=True,
            python_gst_importable=True,
            safe_in_memory_credentials_supported=True,
        ),
    )

    factories = {
        "appsink",
        "videotestsrc",
        "queue",
        "rtspsrc",
        "rtph264depay",
        "h264parse",
        "rtph265depay",
        "h265parse",
        "rtpjpegdepay",
    }

    fake_gst = SimpleNamespace(
        ElementFactory=SimpleNamespace(
            find=lambda name: object() if name in factories else None
        )
    )

    monkeypatch.setattr(
        module,
        "_load_gstreamer",
        lambda: (fake_gst, object()),
    )

    result = current_stream_engine_status()

    assert result.backend_ready is True
    assert result.appsink_available is True
    assert result.videotestsrc_available is True
    assert result.queue_available is True
    assert result.h264_chain_available is True
    assert result.h265_chain_available is True
    assert result.jpeg_chain_available is True

    assert result.safe_in_memory_credentials_required is True
    assert result.tcp_only_enforced is True
    assert result.bounded_sink_queue is True
    assert result.camera_playback_surface_exposed is False
    assert result.camera_playback_performed is False
    assert result.stream_fetch_performed is False
    assert result.control_supported is False
    assert result.device_mutation_performed is False


def test_real_camera_start_is_not_exposed_in_status_contract():
    fields = set(
        module.StreamEngineStatus.model_fields
    )

    assert "camera_playback_surface_exposed" in fields
    assert "camera_playback_performed" in fields
    assert "stream_fetch_performed" in fields


def _guard_session():
    session = object.__new__(GStreamerCameraSession)
    session._lock = __import__("threading").Lock()
    session._basic_auth_requests_blocked = 0
    session._pause_requests_blocked = 0
    session._stopping = False
    session._GstRtsp = SimpleNamespace(
        RTSPHeaderField=SimpleNamespace(
            AUTHORIZATION="authorization"
        ),
        RTSPAuthMethod=SimpleNamespace(
            BASIC="basic",
            DIGEST="digest",
        ),
        RTSPResult=SimpleNamespace(
            OK="ok",
        ),
        RTSPMethod=SimpleNamespace(
            PAUSE="pause",
            PLAY="play",
        ),
    )
    return session


def test_before_send_blocks_basic_authorization():
    session = _guard_session()

    message = SimpleNamespace(
        parse_auth_credentials=lambda _field: [
            SimpleNamespace(scheme="basic")
        ],
        parse_request=lambda: (
            "ok",
            "play",
            "rtsp://example/live",
            "1.0",
        ),
    )

    allowed = session._on_before_send(None, message)

    assert allowed is False
    assert session._basic_auth_requests_blocked == 1
    assert session._pause_requests_blocked == 0


def test_before_send_allows_digest_authorization():
    session = _guard_session()

    message = SimpleNamespace(
        parse_auth_credentials=lambda _field: [
            SimpleNamespace(scheme="digest")
        ],
        parse_request=lambda: (
            "ok",
            "play",
            "rtsp://example/live",
            "1.0",
        ),
    )

    allowed = session._on_before_send(None, message)

    assert allowed is True
    assert session._basic_auth_requests_blocked == 0


def test_before_send_blocks_shutdown_pause():
    session = _guard_session()
    session._stopping = True

    message = SimpleNamespace(
        parse_auth_credentials=lambda _field: [],
        parse_request=lambda: (
            "ok",
            "pause",
            "rtsp://example/live",
            "1.0",
        ),
    )

    allowed = session._on_before_send(None, message)

    assert allowed is False
    assert session._pause_requests_blocked == 1


def test_before_send_allows_non_pause_during_shutdown():
    session = _guard_session()
    session._stopping = True

    message = SimpleNamespace(
        parse_auth_credentials=lambda _field: [],
        parse_request=lambda: (
            "ok",
            "play",
            "rtsp://example/live",
            "1.0",
        ),
    )

    allowed = session._on_before_send(None, message)

    assert allowed is True
    assert session._pause_requests_blocked == 0


def test_start_contract_rejects_cleared_one_shot_session():
    session = object.__new__(GStreamerCameraSession)
    session._pipeline = object()
    session._state = "stopped"
    session._username = None
    session._password = None

    with pytest.raises(
        module.StreamEngineUnavailable,
        match="one-shot",
    ):
        session.start()


def test_session_requires_digest_verified_profile(monkeypatch):
    with pytest.raises(
        StreamProfileUnsupported,
        match="Digest-verified",
    ):
        GStreamerCameraSession(
            _spec(digest_auth_verified=False)
        )
