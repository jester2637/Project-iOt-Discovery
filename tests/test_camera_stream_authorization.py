from __future__ import annotations

import hashlib

import pytest

from iot_discovery.camera_stream_authorization import (
    CameraStreamPermitStore,
    build_stream_execution_intent,
    current_stream_execution_policy,
    require_stream_execution_policy,
    require_stream_playback_policy,
)
from iot_discovery.models import DeviceRecord
from iot_discovery.rtsp_sdp_metadata import (
    RTSPProfileDescription,
    SDPTrack,
)


def _enable_policy(monkeypatch) -> None:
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
        "IOT_DISCOVERY_CAMERA_STREAM_PERMIT_TTL",
        "20",
    )


def _device(ip: str = "192.168.1.10") -> DeviceRecord:
    return DeviceRecord(
        id="camera-1",
        names={"Camera"},
        ip_addresses={ip},
        device_type="network_camera",
        category="security",
        category_confidence=0.99,
        capabilities={"camera.video", "camera.onvif"},
    )


def _profile(
    *,
    token: str = "main",
    codec: str = "H264",
    path: str = "/live/main",
    port: int = 554,
) -> RTSPProfileDescription:
    return RTSPProfileDescription(
        profile_token=token,
        profile_name="Main",
        status="available",
        stream_path=path,
        stream_port=port,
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


def test_policy_is_disabled_by_default(monkeypatch):
    for name in (
        "IOT_DISCOVERY_CAMERA_STREAM_EXECUTION_ENABLED",
        "IOT_DISCOVERY_CAMERA_STREAM_EXECUTION_DEVICES",
        "IOT_DISCOVERY_CAMERA_STREAM_EXECUTION_PROFILES",
        "IOT_DISCOVERY_CAMERA_STREAM_PERMIT_TTL",
        "IOT_DISCOVERY_CAMERA_STREAM_PLAYBACK_ENABLED",
        "IOT_DISCOVERY_CAMERA_STREAM_BOUNDED_SECONDS",
        "IOT_DISCOVERY_CAMERA_STREAM_TARGET_BUFFERS",
        "IOT_DISCOVERY_CAMERA_STREAM_LATENCY_MS",
    ):
        monkeypatch.delenv(name, raising=False)

    policy = current_stream_execution_policy()

    assert policy.enabled is False
    assert policy.playback_enabled is False
    assert policy.allowed_devices == set()
    assert policy.allowed_profiles == set()
    assert policy.permit_ttl_seconds == 20
    assert policy.maximum_permit_ttl_seconds == 30
    assert policy.operator_session_required is True
    assert policy.csrf_required is True
    assert policy.single_use_permits is True
    assert policy.memory_only_permits is True
    assert policy.restart_invalidates_permits is True
    assert policy.playback_surface_exposed is True
    assert policy.bounded_execution_seconds == 3
    assert policy.target_media_buffers == 3
    assert policy.latency_ms == 150


def test_policy_requires_explicit_device_and_profile(monkeypatch):
    _enable_policy(monkeypatch)

    allowed = require_stream_execution_policy(
        "camera-1",
        "main",
    )

    assert allowed.enabled is True

    with pytest.raises(PermissionError):
        require_stream_execution_policy(
            "camera-2",
            "main",
        )

    with pytest.raises(PermissionError):
        require_stream_execution_policy(
            "camera-1",
            "secondary",
        )


def test_playback_requires_independent_gate(monkeypatch):
    _enable_policy(monkeypatch)

    with pytest.raises(
        PermissionError,
        match="playback is disabled",
    ):
        require_stream_playback_policy(
            "camera-1",
            "main",
        )

    monkeypatch.setenv(
        "IOT_DISCOVERY_CAMERA_STREAM_PLAYBACK_ENABLED",
        "1",
    )

    policy = require_stream_playback_policy(
        "camera-1",
        "main",
    )

    assert policy.enabled is True
    assert policy.playback_enabled is True


def test_bounded_playback_settings_are_server_capped(monkeypatch):
    _enable_policy(monkeypatch)
    monkeypatch.setenv(
        "IOT_DISCOVERY_CAMERA_STREAM_BOUNDED_SECONDS",
        "999",
    )
    monkeypatch.setenv(
        "IOT_DISCOVERY_CAMERA_STREAM_TARGET_BUFFERS",
        "999",
    )
    monkeypatch.setenv(
        "IOT_DISCOVERY_CAMERA_STREAM_LATENCY_MS",
        "99999",
    )

    policy = current_stream_execution_policy()

    assert policy.bounded_execution_seconds == 10
    assert policy.target_media_buffers == 30
    assert policy.latency_ms == 1000


def test_intent_is_stable_and_bound_to_registry_profile_and_codec():
    first = build_stream_execution_intent(
        _device(),
        _profile(),
    )
    second = build_stream_execution_intent(
        _device(),
        _profile(),
    )

    assert first == second
    assert first.device_id == "camera-1"
    assert first.profile_token == "main"
    assert first.codec == "H264"
    assert first.stream_path == "/live/main"
    assert first.stream_port == 554
    assert len(first.registry_ip_fingerprint) == 64
    assert len(first.intent_fingerprint) == 64

    changed_ip = build_stream_execution_intent(
        _device("192.168.1.11"),
        _profile(),
    )
    changed_path = build_stream_execution_intent(
        _device(),
        _profile(path="/live/secondary"),
    )
    changed_codec = build_stream_execution_intent(
        _device(),
        _profile(codec="H265"),
    )

    assert changed_ip.intent_fingerprint != first.intent_fingerprint
    assert changed_path.intent_fingerprint != first.intent_fingerprint
    assert changed_codec.intent_fingerprint != first.intent_fingerprint


def test_intent_requires_registry_bound_local_ip():
    device = _device()
    device.ip_addresses = set()

    with pytest.raises(
        ValueError,
        match="registry-bound local IP",
    ):
        build_stream_execution_intent(
            device,
            _profile(),
        )


def test_intent_requires_digest_authenticated_profile():
    profile = _profile()
    profile.digest_auth_used = False

    with pytest.raises(
        ValueError,
        match="Digest-authenticated",
    ):
        build_stream_execution_intent(
            _device(),
            profile,
        )


def test_codec_aliases_normalize_for_execution_intent():
    hevc = build_stream_execution_intent(
        _device(),
        _profile(codec="HEVC"),
    )
    mjpeg = build_stream_execution_intent(
        _device(),
        _profile(codec="MJPEG"),
    )

    assert hevc.codec == "H265"
    assert mjpeg.codec == "JPEG"


def test_unsupported_or_ambiguous_video_profile_is_rejected():
    with pytest.raises(ValueError):
        build_stream_execution_intent(
            _device(),
            _profile(codec="VVC"),
        )

    profile = _profile()
    profile.tracks.append(
        SDPTrack(
            media="video",
            codec="H265",
            clock_rate=90000,
            control_path="trackID=2",
        )
    )

    with pytest.raises(ValueError):
        build_stream_execution_intent(
            _device(),
            profile,
        )


def test_permit_is_digest_only_memory_bound_and_single_use(monkeypatch):
    _enable_policy(monkeypatch)

    store = CameraStreamPermitStore()
    intent = build_stream_execution_intent(
        _device(),
        _profile(),
    )

    issued = store.issue(
        intent,
        operator_cookie="operator-cookie-A",
    )

    assert issued.single_use is True
    assert issued.memory_only is True
    assert issued.playback_performed is False
    assert issued.stream_fetch_performed is False
    assert issued.ttl_seconds == 20
    assert store.active_count() == 1

    rendered_records = repr(store._records)

    assert issued.permit not in rendered_records
    assert hashlib.sha256(
        issued.permit.encode("utf-8")
    ).hexdigest() in store._records

    consumed = store.consume(
        issued.permit,
        intent,
        operator_cookie="operator-cookie-A",
    )

    assert consumed.allowed is True
    assert consumed.single_use_consumed is True
    assert consumed.intent_fingerprint == intent.intent_fingerprint
    assert consumed.playback_performed is False
    assert consumed.stream_fetch_performed is False
    assert store.active_count() == 0

    with pytest.raises(PermissionError):
        store.consume(
            issued.permit,
            intent,
            operator_cookie="operator-cookie-A",
        )


def test_operator_binding_mismatch_burns_permit(monkeypatch):
    _enable_policy(monkeypatch)

    store = CameraStreamPermitStore()
    intent = build_stream_execution_intent(
        _device(),
        _profile(),
    )
    issued = store.issue(
        intent,
        operator_cookie="operator-cookie-A",
    )

    with pytest.raises(
        PermissionError,
        match="operator binding",
    ):
        store.consume(
            issued.permit,
            intent,
            operator_cookie="operator-cookie-B",
        )

    assert store.active_count() == 0


def test_intent_drift_burns_permit(monkeypatch):
    _enable_policy(monkeypatch)

    store = CameraStreamPermitStore()
    original = build_stream_execution_intent(
        _device(),
        _profile(),
    )
    drifted = build_stream_execution_intent(
        _device(),
        _profile(path="/live/other"),
    )

    issued = store.issue(
        original,
        operator_cookie="operator-cookie-A",
    )

    with pytest.raises(
        PermissionError,
        match="prepared intent",
    ):
        store.consume(
            issued.permit,
            drifted,
            operator_cookie="operator-cookie-A",
        )

    assert store.active_count() == 0


def test_expired_permit_is_pruned(monkeypatch):
    _enable_policy(monkeypatch)

    now = [1000.0]
    store = CameraStreamPermitStore(
        clock=lambda: now[0],
    )
    intent = build_stream_execution_intent(
        _device(),
        _profile(),
    )

    issued = store.issue(
        intent,
        operator_cookie="operator-cookie-A",
        ttl_seconds=5,
    )

    assert store.active_count() == 1

    now[0] = 1006.0

    assert store.active_count() == 0

    with pytest.raises(PermissionError):
        store.consume(
            issued.permit,
            intent,
            operator_cookie="operator-cookie-A",
        )


def test_clear_models_restart_invalidation(monkeypatch):
    _enable_policy(monkeypatch)

    store = CameraStreamPermitStore()
    intent = build_stream_execution_intent(
        _device(),
        _profile(),
    )
    issued = store.issue(
        intent,
        operator_cookie="operator-cookie-A",
    )

    assert store.active_count() == 1

    store.clear()

    assert store.active_count() == 0

    with pytest.raises(PermissionError):
        store.consume(
            issued.permit,
            intent,
            operator_cookie="operator-cookie-A",
        )


def test_policy_is_revalidated_at_consume(monkeypatch):
    _enable_policy(monkeypatch)

    store = CameraStreamPermitStore()
    intent = build_stream_execution_intent(
        _device(),
        _profile(),
    )
    issued = store.issue(
        intent,
        operator_cookie="operator-cookie-A",
    )

    monkeypatch.setenv(
        "IOT_DISCOVERY_CAMERA_STREAM_EXECUTION_ENABLED",
        "0",
    )

    with pytest.raises(PermissionError):
        store.consume(
            issued.permit,
            intent,
            operator_cookie="operator-cookie-A",
        )

    assert store.active_count() == 0


def test_ttl_is_capped_at_thirty_seconds(monkeypatch):
    _enable_policy(monkeypatch)

    store = CameraStreamPermitStore()
    intent = build_stream_execution_intent(
        _device(),
        _profile(),
    )

    issued = store.issue(
        intent,
        operator_cookie="operator-cookie-A",
        ttl_seconds=999,
    )

    assert issued.ttl_seconds == 30
