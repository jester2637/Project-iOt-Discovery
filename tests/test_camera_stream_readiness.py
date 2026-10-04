from __future__ import annotations

import asyncio

from iot_discovery import camera_stream_readiness as module
from iot_discovery.camera_stream_readiness import (
    GStreamerBackendStatus,
    camera_stream_readiness,
    current_gstreamer_backend_status,
)
from iot_discovery.models import DeviceRecord
from iot_discovery.rtsp_sdp_metadata import (
    RTSPProfileDescription,
    RTSPSDPMetadata,
    SDPTrack,
)


def run(coro):
    return asyncio.run(coro)


def _camera() -> DeviceRecord:
    return DeviceRecord(
        id="camera",
        names={"Camera"},
        ip_addresses={"192.168.1.10"},
        device_type="network_camera",
        category="security",
        category_confidence=0.99,
        capabilities={"camera.video", "camera.onvif"},
    )


def _safe_backend() -> GStreamerBackendStatus:
    return GStreamerBackendStatus(
        gst_inspect_path="/usr/bin/gst-inspect-1.0",
        gst_launch_path="/usr/bin/gst-launch-1.0",
        version="gst-inspect-1.0 version 1.26.0",
        python_gi_present=True,
        python_gst_importable=True,
        rtspsrc_available=True,
        user_id_property_available=True,
        user_pw_property_available=True,
        protocols_property_available=True,
        latency_property_available=True,
        safe_in_memory_credentials_supported=True,
        cli_backend_detected=True,
    )


def _metadata(codec: str = "H264") -> RTSPSDPMetadata:
    return RTSPSDPMetadata(
        device_id="camera",
        name="Camera",
        status="available",
        onvif_credentials_used=True,
        rtsp_credentials_used=True,
        profiles=[
            RTSPProfileDescription(
                profile_token="main",
                profile_name="Main",
                status="available",
                stream_path="/live/main",
                stream_port=554,
                tracks=[
                    SDPTrack(
                        media="video",
                        codec=codec,
                        clock_rate=90000,
                        control_path="trackID=1",
                    )
                ],
                rtsp_credentials_used=True,
                digest_auth_used=True,
            )
        ],
    )


def test_backend_status_requires_python_properties(monkeypatch):
    monkeypatch.setattr(
        module.shutil,
        "which",
        lambda name: f"/usr/bin/{name}",
    )
    monkeypatch.setattr(
        module,
        "_gstreamer_version",
        lambda _path: "gst-inspect-1.0 version test",
    )
    monkeypatch.setattr(
        module,
        "_gst_element_available",
        lambda _path, element: element == "rtspsrc",
    )
    monkeypatch.setattr(
        module.importlib.util,
        "find_spec",
        lambda name: object() if name == "gi" else None,
    )
    monkeypatch.setattr(
        module,
        "_python_gst_capabilities",
        lambda: (True, True, True, True, True, True),
    )

    status = current_gstreamer_backend_status()

    assert status.python_gst_importable is True
    assert status.rtspsrc_available is True
    assert status.user_id_property_available is True
    assert status.user_pw_property_available is True
    assert status.protocols_property_available is True
    assert status.latency_property_available is True
    assert status.safe_in_memory_credentials_supported is True
    assert status.cli_backend_detected is True

    assert status.cli_credentials_allowed is False
    assert status.shell_execution_allowed is False
    assert status.playback_performed is False
    assert status.credentials_used is False


def test_cli_only_backend_is_not_safe(monkeypatch):
    backend = GStreamerBackendStatus(
        gst_inspect_path="/usr/bin/gst-inspect-1.0",
        gst_launch_path="/usr/bin/gst-launch-1.0",
        rtspsrc_available=True,
        safe_in_memory_credentials_supported=False,
        cli_backend_detected=True,
    )

    monkeypatch.setattr(
        module,
        "current_gstreamer_backend_status",
        lambda: backend,
    )

    async def forbidden_metadata(*args, **kwargs):
        raise AssertionError("metadata discovery should not run")

    monkeypatch.setattr(
        module,
        "discover_rtsp_sdp_metadata",
        forbidden_metadata,
    )

    result = run(camera_stream_readiness(_camera()))

    assert result.status == "unsafe_cli_only"
    assert result.backend.cli_backend_detected is True
    assert result.backend.safe_in_memory_credentials_supported is False
    assert result.playback_performed is False
    assert result.stream_fetch_performed is False


def test_missing_backend_stops_before_metadata(monkeypatch):
    backend = GStreamerBackendStatus(
        rtspsrc_available=False,
    )

    monkeypatch.setattr(
        module,
        "current_gstreamer_backend_status",
        lambda: backend,
    )

    async def forbidden_metadata(*args, **kwargs):
        raise AssertionError("metadata discovery should not run")

    monkeypatch.setattr(
        module,
        "discover_rtsp_sdp_metadata",
        forbidden_metadata,
    )

    result = run(camera_stream_readiness(_camera()))

    assert result.status == "backend_unavailable"
    assert result.playback_performed is False


def test_h264_profile_is_ready_with_safe_backend(monkeypatch):
    monkeypatch.setattr(
        module,
        "current_gstreamer_backend_status",
        _safe_backend,
    )

    async def fake_metadata(*args, **kwargs):
        return _metadata("H264")

    monkeypatch.setattr(
        module,
        "discover_rtsp_sdp_metadata",
        fake_metadata,
    )
    monkeypatch.setattr(
        module,
        "_gst_element_available",
        lambda _path, _element: True,
    )

    result = run(
        camera_stream_readiness(
            _camera(),
            timeout=2.0,
        )
    )

    assert result.status == "ready"
    assert result.metadata_status == "available"
    assert len(result.profiles) == 1

    profile = result.profiles[0]

    assert profile.codecs == ["H264"]
    assert profile.required_elements == [
        "h264parse",
        "rtph264depay",
        "rtspsrc",
    ]
    assert profile.missing_elements == []
    assert profile.supported is True
    assert profile.tcp_only_planned is True
    assert profile.low_latency_planned is True
    assert profile.credentials_embedded_in_arguments is False

    assert result.safe_in_memory_credentials_required is True
    assert result.cli_credentials_allowed is False
    assert result.shell_execution_allowed is False
    assert result.tcp_only_planned is True
    assert result.playback_performed is False
    assert result.rtsp_setup_performed is False
    assert result.rtsp_play_performed is False
    assert result.media_packets_received is False
    assert result.stream_fetch_performed is False
    assert result.control_supported is False
    assert result.device_mutation_performed is False


def test_missing_codec_element_blocks_readiness(monkeypatch):
    monkeypatch.setattr(
        module,
        "current_gstreamer_backend_status",
        _safe_backend,
    )

    async def fake_metadata(*args, **kwargs):
        return _metadata("H264")

    monkeypatch.setattr(
        module,
        "discover_rtsp_sdp_metadata",
        fake_metadata,
    )
    monkeypatch.setattr(
        module,
        "_gst_element_available",
        lambda _path, element: element != "rtph264depay",
    )

    result = run(camera_stream_readiness(_camera()))

    assert result.status == "unsupported_codec"
    assert result.profiles[0].supported is False
    assert result.profiles[0].missing_elements == ["rtph264depay"]
    assert result.playback_performed is False


def test_unknown_codec_blocks_readiness_even_when_elements_exist(monkeypatch):
    monkeypatch.setattr(
        module,
        "current_gstreamer_backend_status",
        _safe_backend,
    )

    async def fake_metadata(*args, **kwargs):
        return _metadata("VVC")

    monkeypatch.setattr(
        module,
        "discover_rtsp_sdp_metadata",
        fake_metadata,
    )
    monkeypatch.setattr(
        module,
        "_gst_element_available",
        lambda _path, _element: True,
    )

    result = run(camera_stream_readiness(_camera()))

    assert result.status == "unsupported_codec"
    assert result.profiles[0].codecs == ["VVC"]
    assert result.profiles[0].supported is False
    assert result.playback_performed is False


def test_metadata_failure_is_reported_without_playback(monkeypatch):
    monkeypatch.setattr(
        module,
        "current_gstreamer_backend_status",
        _safe_backend,
    )

    async def fake_metadata(*args, **kwargs):
        return RTSPSDPMetadata(
            device_id="camera",
            name="Camera",
            status="authentication_failed",
        )

    monkeypatch.setattr(
        module,
        "discover_rtsp_sdp_metadata",
        fake_metadata,
    )

    result = run(camera_stream_readiness(_camera()))

    assert result.status == "metadata_unavailable"
    assert result.metadata_status == "authentication_failed"
    assert result.profiles == []
    assert result.playback_performed is False
