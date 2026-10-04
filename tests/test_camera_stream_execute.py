from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.camera_credentials import CameraCredentialMaterial
from iot_discovery.camera_stream_execution import (
    BoundedCameraStreamExecutionResult,
)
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


def configure_execution(monkeypatch, *, playback: bool) -> None:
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
    monkeypatch.setenv(
        "IOT_DISCOVERY_CAMERA_STREAM_BOUNDED_SECONDS",
        "2",
    )
    monkeypatch.setenv(
        "IOT_DISCOVERY_CAMERA_STREAM_TARGET_BUFFERS",
        "2",
    )
    monkeypatch.setenv(
        "IOT_DISCOVERY_CAMERA_STREAM_LATENCY_MS",
        "175",
    )

    if playback:
        monkeypatch.setenv(
            "IOT_DISCOVERY_CAMERA_STREAM_PLAYBACK_ENABLED",
            "1",
        )
    else:
        monkeypatch.delenv(
            "IOT_DISCOVERY_CAMERA_STREAM_PLAYBACK_ENABLED",
            raising=False,
        )


def install_synthetic_dependencies(monkeypatch, executions):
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
    monkeypatch.setattr(
        app_module,
        "camera_credentials",
        lambda device: CameraCredentialMaterial(
            device_id=device.id,
            credential_key="camera_test",
            username="synthetic-user",
            password="synthetic-secret",
        ),
    )

    def fake_execute(
        spec,
        *,
        device_id,
        credentials,
        target_media_buffers,
        max_seconds,
    ):
        executions.append({
            "spec": spec,
            "device_id": device_id,
            "credential_device_id": credentials.device_id,
            "target_media_buffers": target_media_buffers,
            "max_seconds": max_seconds,
        })
        return BoundedCameraStreamExecutionResult(
            status="media_observed",
            device_id=device_id,
            profile_token=spec.profile_token,
            codec=spec.codec,
            stream_path=spec.stream_path,
            stream_port=spec.stream_port,
            target_media_buffers=target_media_buffers,
            media_buffers_received=target_media_buffers,
            media_bytes_received=4096,
            elapsed_seconds=0.25,
            playback_performed=True,
            stream_fetch_performed=True,
        )

    monkeypatch.setattr(
        app_module,
        "execute_bounded_camera_stream",
        fake_execute,
    )


def test_execute_requires_explicit_live_playback_acknowledgment():
    with TestClient(
        app,
        base_url="https://iot.test",
    ) as client:
        response = client.post(
            "/operator/cameras/camera-1/stream-execution/execute",
            json={
                "profile_token": "main",
                "acknowledge_live_camera_playback": False,
            },
        )

    assert response.status_code == 400
    assert "Explicit acknowledgment" in response.text


def test_playback_gate_denies_before_camera_io(monkeypatch):
    configure_execution(monkeypatch, playback=False)
    monkeypatch.setattr(
        app_module.operator_sessions,
        "verify",
        authenticated_operator,
    )
    monkeypatch.setattr(
        app_module.registry,
        "list_devices",
        lambda: (_ for _ in ()).throw(
            AssertionError(
                "camera I/O must not start while playback is disabled"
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
            "/operator/cameras/camera-1/stream-execution/execute",
            headers={
                "X-IOT-Operator-CSRF": "csrf",
                "X-IOT-Camera-Stream-Permit": "synthetic-permit",
            },
            json={
                "profile_token": "main",
                "acknowledge_live_camera_playback": True,
            },
        )

    assert response.status_code == 403
    assert "playback is disabled" in response.text


def test_missing_permit_denies_before_camera_io(monkeypatch):
    configure_execution(monkeypatch, playback=True)
    monkeypatch.setattr(
        app_module.operator_sessions,
        "verify",
        authenticated_operator,
    )
    monkeypatch.setattr(
        app_module.registry,
        "list_devices",
        lambda: (_ for _ in ()).throw(
            AssertionError(
                "camera I/O must not start without a permit"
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
            "/operator/cameras/camera-1/stream-execution/execute",
            headers={
                "X-IOT-Operator-CSRF": "csrf",
            },
            json={
                "profile_token": "main",
                "acknowledge_live_camera_playback": True,
            },
        )

    assert response.status_code == 403
    assert "single-use camera stream permit" in response.text


def test_prepare_execute_and_replay_are_bounded_and_single_use(monkeypatch):
    configure_execution(monkeypatch, playback=True)
    executions = []
    install_synthetic_dependencies(
        monkeypatch,
        executions,
    )

    with TestClient(
        app,
        base_url="https://iot.test",
    ) as client:
        client.cookies.set(
            "iot_operator_session",
            "operator-cookie",
        )

        prepared = client.post(
            "/operator/cameras/camera-1/stream-execution/prepare",
            headers={
                "X-IOT-Operator-CSRF": "csrf",
            },
            json={
                "profile_token": "main",
                "acknowledge_stream_execution_intent": True,
                "timeout": 2.0,
            },
        )

        assert prepared.status_code == 200
        permit = prepared.json()["permit"]

        executed = client.post(
            "/operator/cameras/camera-1/stream-execution/execute",
            headers={
                "X-IOT-Operator-CSRF": "csrf",
                "X-IOT-Camera-Stream-Permit": permit,
            },
            json={
                "profile_token": "main",
                "acknowledge_live_camera_playback": True,
                "timeout": 2.0,
            },
        )

        replay = client.post(
            "/operator/cameras/camera-1/stream-execution/execute",
            headers={
                "X-IOT-Operator-CSRF": "csrf",
                "X-IOT-Camera-Stream-Permit": permit,
            },
            json={
                "profile_token": "main",
                "acknowledge_live_camera_playback": True,
                "timeout": 2.0,
            },
        )

    assert executed.status_code == 200

    payload = executed.json()

    assert payload["status"] == "media_observed"
    assert payload["authorization_consumed"] is True
    assert payload["operator_session_bound"] is True
    assert payload["csrf_required"] is True
    assert payload["permit_single_use"] is True
    assert payload["target_media_buffers"] == 2
    assert payload["media_buffers_received"] == 2
    assert payload["playback_performed"] is True
    assert payload["stream_fetch_performed"] is True
    assert payload["bounded_execution"] is True
    assert payload["session_closed"] is True
    assert payload["session_credentials_cleared"] is True
    assert payload["raw_media_exposed"] is False
    assert payload["credentials_exposed"] is False
    assert payload["device_mutation_performed"] is False

    rendered = repr(payload)

    assert "synthetic-user" not in rendered
    assert "synthetic-secret" not in rendered
    assert permit not in rendered

    assert len(executions) == 1

    execution = executions[0]

    assert execution["device_id"] == "camera-1"
    assert execution["credential_device_id"] == "camera-1"
    assert execution["target_media_buffers"] == 2
    assert execution["max_seconds"] == 2.0
    assert execution["spec"].latency_ms == 175
    assert execution["spec"].stream_uri == (
        "rtsp://192.168.1.10:554/live/main"
    )

    assert replay.status_code == 403
    assert "invalid, expired, or already used" in replay.text
    assert len(executions) == 1


def test_only_operator_bounded_execute_surface_is_exposed():
    with TestClient(app) as client:
        paths = set(
            client.get("/openapi.json").json()["paths"]
        )

    assert (
        "/operator/cameras/{device_id}/stream-execution/execute"
        in paths
    )

    for forbidden in (
        "/cameras/{device_id}/stream-execution/execute",
        "/cameras/{device_id}/stream-execution/play",
        "/cameras/{device_id}/stream-execution/start",
        "/operator/cameras/{device_id}/stream-execution/play",
        "/operator/cameras/{device_id}/stream-execution/start",
    ):
        assert forbidden not in paths


def test_execution_failure_burns_single_use_permit(monkeypatch):
    configure_execution(monkeypatch, playback=True)
    executions = []
    install_synthetic_dependencies(
        monkeypatch,
        executions,
    )

    failures = []

    def failing_execute(*args, **kwargs):
        failures.append(True)
        raise RuntimeError("synthetic execution failure")

    monkeypatch.setattr(
        app_module,
        "execute_bounded_camera_stream",
        failing_execute,
    )

    with TestClient(
        app,
        base_url="https://iot.test",
    ) as client:
        client.cookies.set(
            "iot_operator_session",
            "operator-cookie",
        )

        prepared = client.post(
            "/operator/cameras/camera-1/stream-execution/prepare",
            headers={"X-IOT-Operator-CSRF": "csrf"},
            json={
                "profile_token": "main",
                "acknowledge_stream_execution_intent": True,
                "timeout": 2.0,
            },
        )

        assert prepared.status_code == 200
        permit = prepared.json()["permit"]

        failed = client.post(
            "/operator/cameras/camera-1/stream-execution/execute",
            headers={
                "X-IOT-Operator-CSRF": "csrf",
                "X-IOT-Camera-Stream-Permit": permit,
            },
            json={
                "profile_token": "main",
                "acknowledge_live_camera_playback": True,
                "timeout": 2.0,
            },
        )

        replay = client.post(
            "/operator/cameras/camera-1/stream-execution/execute",
            headers={
                "X-IOT-Operator-CSRF": "csrf",
                "X-IOT-Camera-Stream-Permit": permit,
            },
            json={
                "profile_token": "main",
                "acknowledge_live_camera_playback": True,
                "timeout": 2.0,
            },
        )

    assert failed.status_code == 502
    assert "Bounded camera stream execution failed" in failed.text
    assert len(failures) == 1

    assert replay.status_code == 403
    assert "invalid, expired, or already used" in replay.text
    assert len(failures) == 1


def test_playback_gate_is_revalidated_before_permit_consume(monkeypatch):
    configure_execution(monkeypatch, playback=True)
    executions = []
    install_synthetic_dependencies(
        monkeypatch,
        executions,
    )

    with TestClient(
        app,
        base_url="https://iot.test",
    ) as client:
        client.cookies.set(
            "iot_operator_session",
            "operator-cookie",
        )

        prepared = client.post(
            "/operator/cameras/camera-1/stream-execution/prepare",
            headers={"X-IOT-Operator-CSRF": "csrf"},
            json={
                "profile_token": "main",
                "acknowledge_stream_execution_intent": True,
                "timeout": 2.0,
            },
        )

        assert prepared.status_code == 200
        permit = prepared.json()["permit"]

        async def metadata_then_close_gate(device, *, timeout):
            monkeypatch.setenv(
                "IOT_DISCOVERY_CAMERA_STREAM_PLAYBACK_ENABLED",
                "0",
            )
            return camera_metadata()

        monkeypatch.setattr(
            app_module,
            "discover_rtsp_sdp_metadata",
            metadata_then_close_gate,
        )

        denied = client.post(
            "/operator/cameras/camera-1/stream-execution/execute",
            headers={
                "X-IOT-Operator-CSRF": "csrf",
                "X-IOT-Camera-Stream-Permit": permit,
            },
            json={
                "profile_token": "main",
                "acknowledge_live_camera_playback": True,
                "timeout": 2.0,
            },
        )

        assert denied.status_code == 403
        assert "playback is disabled" in denied.text
        assert len(executions) == 0
        assert app_module.camera_stream_permits.active_count() == 1
