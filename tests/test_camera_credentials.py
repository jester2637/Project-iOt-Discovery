from __future__ import annotations

from pathlib import Path

import pytest

from iot_discovery.camera_credentials import (
    CameraCredentialsNotConfigured,
    camera_credential_key,
    camera_credentials,
    current_camera_credential_status,
)
from iot_discovery.models import DeviceRecord, ServiceObservation


def _camera(device_id: str = "camera-123") -> DeviceRecord:
    return DeviceRecord(
        id=device_id,
        names={"Front Camera"},
        device_type="network_camera",
        category="security",
        category_confidence=0.99,
        capabilities={
            "camera.video",
            "camera.stream.rtsp",
            "camera.onvif",
        },
        services=[
            ServiceObservation(
                service_type="_rtsp._tcp.local.",
                host="front-camera.local",
                port=554,
            ),
            ServiceObservation(
                service_type="_onvif._tcp.local.",
                host="front-camera.local",
                port=80,
            ),
        ],
    )


def test_credential_key_is_deterministic_and_does_not_embed_device_id():
    first = camera_credential_key("camera-123")
    second = camera_credential_key("camera-123")
    other = camera_credential_key("camera-456")

    assert first == second
    assert first != other
    assert first.startswith("camera_")
    assert "camera-123" not in first
    assert len(first) == len("camera_") + 24


def test_empty_device_id_is_rejected():
    with pytest.raises(ValueError, match="must not be empty"):
        camera_credential_key("   ")


def test_status_is_unconfigured_without_systemd_credentials(monkeypatch):
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)

    status = current_camera_credential_status(_camera())

    assert status.configured is False
    assert status.username_configured is False
    assert status.password_configured is False
    assert status.source == "none"
    assert status.supported_protocols == ["onvif", "rtsp"]
    assert status.raw_credentials_exposed is False
    assert status.persisted_to_database is False
    assert status.environment_secret_fallback_allowed is False


def test_environment_username_password_are_ignored(monkeypatch):
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    monkeypatch.setenv("IOT_DISCOVERY_CAMERA_USERNAME", "should-not-be-used")
    monkeypatch.setenv("IOT_DISCOVERY_CAMERA_PASSWORD", "should-not-be-used")

    status = current_camera_credential_status(_camera())

    assert status.configured is False
    assert status.source == "none"

    with pytest.raises(CameraCredentialsNotConfigured):
        camera_credentials(_camera())


def test_systemd_credentials_are_loaded_per_device(monkeypatch, tmp_path):
    camera = _camera("front-camera-device")
    key = camera_credential_key(camera.id)

    (tmp_path / f"{key}_username").write_text(
        "camera-user\n",
        encoding="utf-8",
    )
    (tmp_path / f"{key}_password").write_text(
        "super-secret-camera-password\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))

    status = current_camera_credential_status(camera)

    assert status.configured is True
    assert status.username_configured is True
    assert status.password_configured is True
    assert status.source == "systemd_credentials"
    assert status.credential_key == key

    material = camera_credentials(camera)

    assert material.username == "camera-user"
    assert material.password == "super-secret-camera-password"
    assert material.source == "systemd_credentials"

    representation = repr(material)

    assert "camera-user" not in representation
    assert "super-secret-camera-password" not in representation
    assert "username=<redacted>" in representation
    assert "password=<redacted>" in representation


def test_credentials_are_strictly_device_scoped(monkeypatch, tmp_path):
    first = _camera("camera-one")
    second = _camera("camera-two")

    first_key = camera_credential_key(first.id)

    (tmp_path / f"{first_key}_username").write_text(
        "first-user",
        encoding="utf-8",
    )
    (tmp_path / f"{first_key}_password").write_text(
        "first-password",
        encoding="utf-8",
    )

    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))

    assert current_camera_credential_status(first).configured is True
    assert current_camera_credential_status(second).configured is False

    with pytest.raises(CameraCredentialsNotConfigured):
        camera_credentials(second)


def test_partial_credential_pair_is_not_configured(monkeypatch, tmp_path):
    camera = _camera()
    key = camera_credential_key(camera.id)

    (tmp_path / f"{key}_username").write_text(
        "camera-user",
        encoding="utf-8",
    )

    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))

    status = current_camera_credential_status(camera)

    assert status.configured is False
    assert status.username_configured is True
    assert status.password_configured is False
    assert status.source == "systemd_credentials"


def test_status_payload_contains_no_secret_values(monkeypatch, tmp_path):
    camera = _camera()
    key = camera_credential_key(camera.id)

    username = "user-never-return-this"
    password = "password-never-return-this"

    (tmp_path / f"{key}_username").write_text(username, encoding="utf-8")
    (tmp_path / f"{key}_password").write_text(password, encoding="utf-8")

    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))

    payload = current_camera_credential_status(camera).model_dump(mode="json")
    rendered = repr(payload)

    assert username not in rendered
    assert password not in rendered
    assert "username" not in payload
    assert "password" not in payload
    assert payload["raw_credentials_exposed"] is False
    assert payload["persisted_to_database"] is False


def test_non_camera_has_no_supported_credential_protocols(monkeypatch):
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)

    sensor = DeviceRecord(
        id="sensor-1",
        names={"Window Sensor"},
        category="security",
        category_confidence=0.9,
    )

    status = current_camera_credential_status(sensor)

    assert status.supported_protocols == []
