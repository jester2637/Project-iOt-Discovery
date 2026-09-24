from __future__ import annotations

import math
import os
from typing import Any

from kasa import Credentials, Discover
from pydantic import BaseModel

from .models import DeviceRecord


class KasaCredentialsNotConfigured(RuntimeError):
    pass


class KasaCredentialStatus(BaseModel):
    configured: bool
    username_configured: bool
    password_configured: bool
    source: str = "environment"


class KasaState(BaseModel):
    device_id: str
    device_name: str
    model: str | None = None
    is_on: bool
    brightness: int | None = None
    read_only: bool = True


def current_kasa_credential_status() -> KasaCredentialStatus:
    username = os.environ.get("IOT_DISCOVERY_KASA_USERNAME", "")
    password = os.environ.get("IOT_DISCOVERY_KASA_PASSWORD", "")
    return KasaCredentialStatus(
        configured=bool(username and password),
        username_configured=bool(username),
        password_configured=bool(password),
    )


def _credentials_from_environment() -> Credentials:
    status = current_kasa_credential_status()
    if not status.configured:
        raise KasaCredentialsNotConfigured("Kasa credentials are not configured")
    return Credentials(
        username=os.environ["IOT_DISCOVERY_KASA_USERNAME"],
        password=os.environ["IOT_DISCOVERY_KASA_PASSWORD"],
    )


def _brightness_from_device(device: object) -> int | None:
    features = getattr(device, "features", {})
    if not isinstance(features, dict):
        return None
    feature = features.get("brightness")
    value: Any = getattr(feature, "value", None) if feature is not None else None
    return int(value) if isinstance(value, (int, float)) else None


async def read_kasa_state(device: DeviceRecord, timeout: float = 3.0) -> KasaState:
    credentials = _credentials_from_environment()
    if "kasa.local" not in device.capabilities:
        raise ValueError("Device is not a verified Kasa target")

    ipv4 = sorted(value for value in device.ip_addresses if ":" not in value)
    if not ipv4:
        raise ValueError("Device has no IPv4 address")
    expected_macs = {value.lower() for value in device.mac_addresses}
    timeout_seconds = max(1, int(math.ceil(timeout)))

    kasa_device = None
    try:
        kasa_device = await Discover.discover_single(
            ipv4[0],
            discovery_timeout=timeout_seconds,
            timeout=timeout_seconds,
            credentials=credentials,
        )
        if kasa_device is None:
            raise RuntimeError("Kasa device did not respond")
        found_mac = str(getattr(kasa_device, "mac", "") or "").lower()
        if expected_macs and (not found_mac or found_mac not in expected_macs):
            raise RuntimeError("Kasa identity verification failed")
        await kasa_device.update()
        return KasaState(
            device_id=device.id,
            device_name=device.display_name,
            model=str(getattr(kasa_device, "model", "") or device.model or "") or None,
            is_on=bool(kasa_device.is_on),
            brightness=_brightness_from_device(kasa_device),
        )
    finally:
        if kasa_device is not None:
            try:
                await kasa_device.protocol.close()
            except Exception:
                pass
