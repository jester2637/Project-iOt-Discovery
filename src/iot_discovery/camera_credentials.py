from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from .camera_access import build_camera_access_inventory
from .models import DeviceRecord


CameraCredentialProtocol = Literal["rtsp", "onvif"]


class CameraCredentialStatus(BaseModel):
    device_id: str
    credential_key: str
    source: str
    username_configured: bool
    password_configured: bool
    configured: bool
    supported_protocols: list[CameraCredentialProtocol]
    raw_credentials_exposed: bool = False
    persisted_to_database: bool = False
    environment_secret_fallback_allowed: bool = False


@dataclass(frozen=True, repr=False)
class CameraCredentialMaterial:
    device_id: str
    credential_key: str
    username: str
    password: str
    source: str = "systemd_credentials"

    def __repr__(self) -> str:
        return (
            "CameraCredentialMaterial("
            f"device_id={self.device_id!r}, "
            f"credential_key={self.credential_key!r}, "
            "username=<redacted>, password=<redacted>, "
            f"source={self.source!r})"
        )


class CameraCredentialsNotConfigured(RuntimeError):
    pass


def camera_credential_key(device_id: str) -> str:
    normalized = device_id.strip()
    if not normalized:
        raise ValueError("device_id must not be empty")
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]
    return f"camera_{digest}"


def _read_secret(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""


def _credential_paths(device_id: str) -> tuple[str, Path | None, Path | None]:
    key = camera_credential_key(device_id)
    credentials_dir = os.environ.get("CREDENTIALS_DIRECTORY", "").strip()
    if not credentials_dir:
        return key, None, None
    base = Path(credentials_dir)
    return key, base / f"{key}_username", base / f"{key}_password"


def _credential_values(device_id: str) -> tuple[str, str, str, str]:
    key, username_path, password_path = _credential_paths(device_id)
    if username_path is None or password_path is None:
        return key, "", "", "none"

    username = _read_secret(username_path)
    password = _read_secret(password_path)
    source = (
        "systemd_credentials"
        if username_path.exists() or password_path.exists()
        else "none"
    )
    return key, username, password, source


def supported_camera_credential_protocols(
    device: DeviceRecord,
) -> list[CameraCredentialProtocol]:
    inventory = build_camera_access_inventory([device])
    if not inventory.cameras:
        return []

    supported: set[CameraCredentialProtocol] = set()
    for path in inventory.cameras[0].access_paths:
        if path.protocol == "rtsp":
            supported.add("rtsp")
        elif path.protocol == "onvif":
            supported.add("onvif")
    return sorted(supported)


def current_camera_credential_status(
    device: DeviceRecord,
) -> CameraCredentialStatus:
    key, username, password, source = _credential_values(device.id)
    return CameraCredentialStatus(
        device_id=device.id,
        credential_key=key,
        source=source,
        username_configured=bool(username),
        password_configured=bool(password),
        configured=bool(username and password),
        supported_protocols=supported_camera_credential_protocols(device),
    )


def camera_credentials(
    device: DeviceRecord,
) -> CameraCredentialMaterial:
    key, username, password, source = _credential_values(device.id)
    if not username or not password:
        raise CameraCredentialsNotConfigured(
            "Camera credentials are not configured for this device."
        )
    return CameraCredentialMaterial(
        device_id=device.id,
        credential_key=key,
        username=username,
        password=password,
        source=source,
    )
