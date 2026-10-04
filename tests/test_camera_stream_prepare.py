from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.models import DeviceRecord
from iot_discovery.operator_sessions import OperatorSessionStatus
from iot_discovery.rtsp_sdp_metadata import (
    RTSPProfileDescription,
    RTSPSDPMetadata,
    SDPTrack,
)


def authenticated_operator(*args, **kwargs):
    return OperatorSessionStatus(
        authenticated=True,
        expires_at="2099-01-01T00:00:00Z",
        csrf_required=True,
        reason="Operator session accepted.",
    )


def camera_device() -> DeviceRecord:
    return DeviceRecord(
        id="camera-1",
        names={"Camera"},
        ip_addresses={"192.168.1.10"},
        device_type="network_camera",
        category="security",
        category_confidence=0.99,
        capabilities={"camera.video", "camera.onvif"},
    )


def camera_metadata() -> RTSPSDPMetadata:
    return RTSPSDPMetadata(
        device_id="camera-1",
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
                        codec="H264",
                        clock_rate=90000,
                        control_path="trackID=1",
                    )
                ],
                rtsp_credentials_used=True,
                digest_auth_used=True,
            )
        ],
    )


def configure_stream_policy(monkeypatch):
    monkeypatch.setenv(
        "IOT_DISCOVERY_CAMERA_STREAM_EXECUTION_ENABLED",
        "1",
    )
    monkeypatch.setenv(
        "IOT_DISCOVERY_CAMERA_STREAM_EXECUTION_DEVICES",
        "camera-1",
    )
    monkeypatch.setenv(
        "IOT_DISCOVERY_CAMERA_STREAM_EXECUTION_PROFILES",
        "main",
    )


def test_prepare_requires_explicit_acknowledgment(monkeypatch):
    configure_stream_policy(monkeypatch)
    monkeypatch.setattr(
        app_module.operator_sessions,
        "verify",
        authenticated_operator,
    )

    with TestClient(
        app,
        base_url="https://iot.test",
    ) as client:
        client.cookies.set(
            "iot_operator_session",
            "operator-cookie",
        )
        response = client.post(
            "/operator/cameras/camera-1/stream-execution/prepare",
            headers={"X-IOT-Operator-CSRF": "csrf"},
            json={
                "profile_token": "main",
                "acknowledge_stream_execution_intent": False,
            },
        )

    assert response.status_code == 400
    assert "Explicit acknowledgment" in response.text


def test_prepare_defaults_denied_before_camera_io(monkeypatch):
    monkeypatch.setattr(
        app_module.operator_sessions,
        "verify",
        authenticated_operator,
    )
    monkeypatch.delenv(
        "IOT_DISCOVERY_CAMERA_STREAM_EXECUTION_ENABLED",
        raising=False,
    )
    monkeypatch.setattr(
        app_module.registry,
        "list_devices",
        lambda: (_ for _ in ()).throw(
            AssertionError(
                "camera I/O must not start while stream execution is disabled"
            )
        ),
    )

    with TestClient(
        app,
        base_url="https://iot.test",
    ) as client:
        client.cookies.set(
            "iot_operator_session",
            "operator-cookie",
        )
        response = client.post(
            "/operator/cameras/camera-1/stream-execution/prepare",
            headers={"X-IOT-Operator-CSRF": "csrf"},
            json={
                "profile_token": "main",
                "acknowledge_stream_execution_intent": True,
            },
        )

    assert response.status_code == 403
    assert "disabled by default" in response.text


def test_prepare_issues_bound_permit_without_playback(monkeypatch):
    configure_stream_policy(monkeypatch)

    monkeypatch.setattr(
        app_module.operator_sessions,
        "verify",
        authenticated_operator,
    )

    async def fake_devices():
        return [camera_device()]

    async def fake_metadata(device, *, timeout):
        assert device.id == "camera-1"
        assert timeout == 2.0
        return camera_metadata()

    monkeypatch.setattr(
        app_module.registry,
        "list_devices",
        fake_devices,
    )
    monkeypatch.setattr(
        app_module,
        "discover_rtsp_sdp_metadata",
        fake_metadata,
    )
    monkeypatch.setattr(
        app_module,
        "current_stream_engine_status",
        lambda: SimpleNamespace(
            backend_ready=True,
        ),
    )

    with TestClient(
        app,
        base_url="https://iot.test",
    ) as client:
        client.cookies.set(
            "iot_operator_session",
            "operator-cookie",
        )
        response = client.post(
            "/operator/cameras/camera-1/stream-execution/prepare",
            headers={"X-IOT-Operator-CSRF": "csrf"},
            json={
                "profile_token": "main",
                "acknowledge_stream_execution_intent": True,
                "timeout": 2.0,
            },
        )

        policy = client.get(
            "/cameras/stream-execution-policy"
        ).json()

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"

    payload = response.json()

    assert payload["prepared"] is True
    assert payload["permit_header"] == "X-IOT-Camera-Stream-Permit"
    assert payload["device_id"] == "camera-1"
    assert payload["profile_token"] == "main"
    assert payload["codec"] == "H264"
    assert payload["stream_path"] == "/live/main"
    assert payload["stream_port"] == 554
    assert payload["single_use"] is True
    assert payload["memory_only"] is True
    assert payload["operator_session_bound"] is True
    assert payload["csrf_required"] is True
    assert payload["execution_surface_exposed"] is True
    assert payload["playback_enabled"] is False
    assert payload["playback_performed"] is False
    assert payload["stream_fetch_performed"] is False
    assert payload["device_mutation_performed"] is False
    assert len(payload["permit"]) >= 32
    assert len(payload["intent_fingerprint"]) == 64

    assert policy["active_permits"] == 1
    assert policy["permit_tokens_exposed_in_status"] is False
    assert policy["execution_surface_exposed"] is True
    assert policy["playback_enabled"] is False
    assert policy["playback_performed"] is False
    assert policy["stream_fetch_performed"] is False


def test_stream_execution_surface_has_prepare_and_bounded_execute_only():
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()

    paths = set(schema["paths"])

    assert (
        "/operator/cameras/{device_id}/stream-execution/prepare"
        in paths
    )
    assert "/cameras/stream-execution-policy" in paths

    assert (
        "/operator/cameras/{device_id}/stream-execution/execute"
        in paths
    )

    for forbidden in (
        "/operator/cameras/{device_id}/stream-execution/play",
        "/operator/cameras/{device_id}/stream-execution/start",
        "/cameras/{device_id}/stream-execution/execute",
        "/cameras/{device_id}/stream-execution/play",
        "/cameras/{device_id}/stream-execution/start",
    ):
        assert forbidden not in paths


def test_prepare_requires_authenticated_operator_session(monkeypatch):
    configure_stream_policy(monkeypatch)

    with TestClient(
        app,
        base_url="https://iot.test",
    ) as client:
        response = client.post(
            "/operator/cameras/camera-1/stream-execution/prepare",
            headers={"X-IOT-Operator-CSRF": "csrf"},
            json={
                "profile_token": "main",
                "acknowledge_stream_execution_intent": True,
            },
        )

    assert response.status_code == 403


def test_security_policy_advertises_closed_stream_execution_gate(monkeypatch):
    monkeypatch.delenv(
        "IOT_DISCOVERY_CAMERA_STREAM_EXECUTION_ENABLED",
        raising=False,
    )
    monkeypatch.delenv(
        "IOT_DISCOVERY_CAMERA_STREAM_EXECUTION_DEVICES",
        raising=False,
    )
    monkeypatch.delenv(
        "IOT_DISCOVERY_CAMERA_STREAM_EXECUTION_PROFILES",
        raising=False,
    )
    monkeypatch.delenv(
        "IOT_DISCOVERY_CAMERA_STREAM_PLAYBACK_ENABLED",
        raising=False,
    )

    with TestClient(app) as client:
        payload = client.get("/security-policy").json()

    assert payload["camera_stream_execution_enabled"] is False
    assert payload["camera_stream_playback_enabled"] is False
    assert payload["camera_stream_execution_allowed_device_count"] == 0
    assert payload["camera_stream_execution_allowed_profile_count"] == 0
    assert payload["camera_stream_execution_permit_ttl_seconds"] == 20
    assert payload["camera_stream_execution_permit_max_ttl_seconds"] == 30
    assert payload["camera_stream_execution_requires_operator_session"] is True
    assert payload["camera_stream_execution_requires_csrf"] is True
    assert payload["camera_stream_execution_permits_single_use"] is True
    assert payload["camera_stream_execution_permits_memory_only"] is True
    assert payload["camera_stream_execution_restart_invalidates_permits"] is True
    assert payload["camera_stream_execution_playback_surface_exposed"] is True
    assert payload["camera_stream_execution_bounded_seconds"] == 3
    assert payload["camera_stream_execution_target_media_buffers"] == 3
    assert payload["camera_stream_execution_latency_ms"] == 150
