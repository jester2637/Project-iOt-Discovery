from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import ssl
from pathlib import Path
from typing import Any

import websockets
from pydantic import BaseModel, Field

from .models import DeviceRecord


class LGWebOSCredentialsNotConfigured(RuntimeError):
    pass


class LGWebOSCertificateMismatch(RuntimeError):
    pass


class LGWebOSPairingRequired(RuntimeError):
    pass


class LGWebOSRequestError(RuntimeError):
    """A rejected read, carrying only a sanitized error identifier."""
    pass


def _read_error_identifier(response: dict[str, Any]) -> str:
    # Do not expose remote error text: it may contain arbitrary data.
    error = response.get("error")
    if isinstance(error, str):
        match = re.match(r"^\s*([1-5][0-9]{2})(?:\s|$)", error)
        if match:
            return f"ssap_error_{match.group(1)}"
    payload = response.get("payload")
    code = payload.get("errorCode") if isinstance(payload, dict) else None
    if type(code) is int and 100 <= code <= 599:
        return f"ssap_error_{code}"
    return "request_failed"


class LGWebOSCredentialStatus(BaseModel):
    configured: bool
    client_key_configured: bool
    certificate_pin_configured: bool
    source: str
    per_device_configured_count: int = 0
    per_device_device_ids: list[str] = Field(default_factory=list)


class LGWebOSState(BaseModel):
    adapter_id: str = "lg-webos-ssap"
    read_only: bool = True
    verified: bool = False
    registered: bool = False
    endpoint: str | None = None
    certificate_sha256: str | None = None
    volume: int | None = None
    muted: bool | None = None
    power_on: bool | None = None
    power_state: str | None = None
    current_app_id: str | None = None
    errors: dict[str, str] = Field(default_factory=dict)
    error: str | None = None


class LGWebOSPairResult(BaseModel):
    paired: bool = False
    endpoint: str
    certificate_sha256: str
    client_key: str | None = None
    prompt_seen: bool = False
    error: str | None = None


_READ_ONLY_PERMISSIONS = (
    "READ_APP_STATUS",
    "READ_POWER_STATE",
    "CONTROL_AUDIO",
)

_READ_ONLY_URIS = frozenset({
    "ssap://audio/getVolume",
    "ssap://audio/getStatus",
    "ssap://com.webos.service.tvpower/power/getPowerState",
    "ssap://com.webos.applicationManager/getForegroundAppInfo",
})

_FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")


def _read_secret(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""


_DEVICE_KEY_PREFIX = "lg_webos_client_key_"
_DEVICE_PIN_PREFIX = "lg_webos_cert_sha256_"


def _device_credential_ids(base: Path) -> list[str]:
    key_ids = {
        path.name[len(_DEVICE_KEY_PREFIX):]
        for path in base.glob(f"{_DEVICE_KEY_PREFIX}*")
        if path.is_file() and path.name[len(_DEVICE_KEY_PREFIX):]
    }
    pin_ids = {
        path.name[len(_DEVICE_PIN_PREFIX):]
        for path in base.glob(f"{_DEVICE_PIN_PREFIX}*")
        if path.is_file() and path.name[len(_DEVICE_PIN_PREFIX):]
    }
    # Any per-device artifact selects isolated mode, even an incomplete pair.
    return sorted(key_ids | pin_ids)


def _credential_values(device: DeviceRecord | None = None) -> tuple[str, str, str]:
    credentials_dir = os.environ.get("CREDENTIALS_DIRECTORY", "").strip()
    if credentials_dir:
        base = Path(credentials_dir)
        configured_device_ids = _device_credential_ids(base)
        if configured_device_ids:
            if device is None:
                return "", "", "systemd_credentials_per_device"
            if device.id not in configured_device_ids:
                return "", "", "systemd_credentials_device_unconfigured"
            key_path = base / f"{_DEVICE_KEY_PREFIX}{device.id}"
            pin_path = base / f"{_DEVICE_PIN_PREFIX}{device.id}"
            return (
                _read_secret(key_path),
                _read_secret(pin_path),
                "systemd_credentials_device",
            )
        key_path = base / "lg_webos_client_key"
        pin_path = base / "lg_webos_cert_sha256"
        if key_path.exists() or pin_path.exists():
            return _read_secret(key_path), _read_secret(pin_path), "systemd_credentials"

    key_file = os.environ.get("IOT_DISCOVERY_LG_WEBOS_CLIENT_KEY_FILE", "").strip()
    pin_file = os.environ.get("IOT_DISCOVERY_LG_WEBOS_CERT_SHA256_FILE", "").strip()
    if key_file or pin_file:
        key = _read_secret(Path(key_file)) if key_file else ""
        pin = _read_secret(Path(pin_file)) if pin_file else ""
        return key, pin, "files"

    key = os.environ.get("IOT_DISCOVERY_LG_WEBOS_CLIENT_KEY", "").strip()
    pin = os.environ.get("IOT_DISCOVERY_LG_WEBOS_CERT_SHA256", "").strip()
    source = "environment" if key or pin else "none"
    return key, pin, source


def normalize_certificate_sha256(value: str) -> str:
    normalized = value.strip().lower().replace(":", "")
    if not _FINGERPRINT_RE.fullmatch(normalized):
        raise ValueError("LG webOS certificate SHA-256 must be exactly 64 hexadecimal characters.")
    return normalized


def current_lg_webos_credential_status(
    device: DeviceRecord | None = None,
) -> LGWebOSCredentialStatus:
    key, pin, source = _credential_values(device)
    pin_ok = False
    if pin:
        try:
            normalize_certificate_sha256(pin)
            pin_ok = True
        except ValueError:
            pin_ok = False
    configured_device_ids: list[str] = []
    credentials_dir = os.environ.get("CREDENTIALS_DIRECTORY", "").strip()
    if credentials_dir:
        base = Path(credentials_dir)
        for device_id in _device_credential_ids(base):
            device_key = _read_secret(base / f"{_DEVICE_KEY_PREFIX}{device_id}")
            device_pin = _read_secret(base / f"{_DEVICE_PIN_PREFIX}{device_id}")
            if not device_key:
                continue
            try:
                normalize_certificate_sha256(device_pin)
            except ValueError:
                continue
            configured_device_ids.append(device_id)
    aggregate_per_device = device is None and bool(configured_device_ids)
    if aggregate_per_device and source == "none":
        source = "systemd_credentials_per_device"
    return LGWebOSCredentialStatus(
        configured=bool(key and pin_ok) or aggregate_per_device,
        client_key_configured=bool(key) or aggregate_per_device,
        certificate_pin_configured=pin_ok or aggregate_per_device,
        source=source,
        per_device_configured_count=len(configured_device_ids),
        per_device_device_ids=configured_device_ids,
    )


def _lg_device(device: DeviceRecord) -> bool:
    text = " ".join([
        device.display_name, device.vendor or "", device.model or "", device.device_type or ""
    ]).lower()
    return "lg" in text or "webos" in text


def _ipv4(device: DeviceRecord) -> str | None:
    values = sorted(value for value in device.ip_addresses if ":" not in value)
    return values[0] if values else None


def _ssl_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def _fingerprint(websocket: Any) -> str:
    ssl_object = websocket.transport.get_extra_info("ssl_object")
    certificate = ssl_object.getpeercert(binary_form=True) if ssl_object else None
    if not certificate:
        raise LGWebOSCertificateMismatch("LG webOS TLS peer certificate is unavailable.")
    return hashlib.sha256(certificate).hexdigest()


def _registration_message(client_key: str | None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "forcePairing": False,
        "pairingType": "PROMPT",
        "manifest": {
            "manifestVersion": 1,
            "permissions": list(_READ_ONLY_PERMISSIONS),
        },
    }
    if client_key:
        payload["client-key"] = client_key
    return {"id": "register_0", "type": "register", "payload": payload}


async def _recv_json(websocket: Any, timeout: float) -> dict[str, Any]:
    raw = await asyncio.wait_for(websocket.recv(), timeout=timeout)
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("LG webOS response is not an object")
    return payload


async def _open_pinned(ip: str, expected_pin: str, timeout: float):
    endpoint = f"wss://{ip}:3001/"
    websocket = await websockets.connect(
        endpoint,
        ssl=_ssl_context(),
        open_timeout=timeout,
        close_timeout=1.0,
        ping_interval=None,
    )
    actual = _fingerprint(websocket)
    if actual != expected_pin:
        await websocket.close()
        raise LGWebOSCertificateMismatch(
            f"LG webOS TLS certificate fingerprint mismatch for {ip}."
        )
    return endpoint, actual, websocket


async def _register_existing(websocket: Any, client_key: str, timeout: float) -> None:
    await websocket.send(json.dumps(_registration_message(client_key), separators=(",", ":")))
    response = await _recv_json(websocket, timeout)
    if response.get("type") == "registered":
        returned_key = str((response.get("payload") or {}).get("client-key") or "")
        if returned_key and returned_key != client_key:
            raise LGWebOSPairingRequired("LG webOS returned a different client key.")
        return
    if response.get("type") == "response" and (response.get("payload") or {}).get("pairingType"):
        raise LGWebOSPairingRequired("LG webOS client key is not currently authorized.")
    raise LGWebOSPairingRequired(str(response.get("error") or "LG webOS registration failed."))


async def _request_read_only(
    websocket: Any,
    request_id: str,
    uri: str,
    timeout: float,
) -> dict[str, Any]:
    if uri not in _READ_ONLY_URIS:
        raise ValueError(f"LG webOS URI is not in the read-only allowlist: {uri}")
    message = {"id": request_id, "type": "request", "uri": uri, "payload": {}}
    await websocket.send(json.dumps(message, separators=(",", ":")))
    response = await _recv_json(websocket, timeout)
    if response.get("type") == "error":
        raise LGWebOSRequestError(_read_error_identifier(response))
    payload = response.get("payload") or {}
    if not isinstance(payload, dict):
        raise ValueError("LG webOS read response payload is not an object")
    if payload.get("returnValue") is False:
        raise LGWebOSRequestError(_read_error_identifier(response))
    return payload


def _power_on(value: Any) -> bool | None:
    if not isinstance(value, str):
        return None
    return {
        "active": True,
        "power off": False,
        "suspend": False,
        "active standby": False,
    }.get(value.strip().casefold())


async def read_lg_webos_state(device: DeviceRecord, timeout: float = 3.0) -> LGWebOSState:
    if not _lg_device(device):
        return LGWebOSState(error="vendor_fingerprint_mismatch")
    ip = _ipv4(device)
    if not ip:
        return LGWebOSState(error="missing_ipv4")
    client_key, pin, _source = _credential_values(device)
    if not client_key or not pin:
        return LGWebOSState(error="credentials_not_configured")
    try:
        expected_pin = normalize_certificate_sha256(pin)
    except ValueError:
        return LGWebOSState(error="invalid_certificate_pin")
    endpoint = f"wss://{ip}:3001/"
    try:
        endpoint, actual_pin, websocket = await _open_pinned(ip, expected_pin, timeout)
    except Exception as exc:
        return LGWebOSState(endpoint=endpoint, error=type(exc).__name__)
    try:
        try:
            await _register_existing(websocket, client_key, timeout)
        except Exception as exc:
            return LGWebOSState(
                endpoint=endpoint,
                certificate_sha256=actual_pin,
                error=type(exc).__name__,
            )
        state = LGWebOSState(
            verified=True,
            registered=True,
            endpoint=endpoint,
            certificate_sha256=actual_pin,
        )
        requests = (
            ("volume", "ssap://audio/getVolume"),
            ("audio", "ssap://audio/getStatus"),
            ("power", "ssap://com.webos.service.tvpower/power/getPowerState"),
            ("app", "ssap://com.webos.applicationManager/getForegroundAppInfo"),
        )
        for request_id, uri in requests:
            try:
                payload = await _request_read_only(websocket, request_id, uri, timeout)
            except LGWebOSRequestError as exc:
                state.errors[request_id] = str(exc)
                continue
            except Exception as exc:
                state.errors[request_id] = type(exc).__name__
                continue
            if request_id == "volume":
                volume_payload = payload.get("volumeStatus", payload)
                if isinstance(volume_payload, dict):
                    value = volume_payload.get("volume")
                    if isinstance(value, int) and not isinstance(value, bool):
                        state.volume = value
                    muted = volume_payload.get("mute")
                    if isinstance(muted, bool):
                        state.muted = muted
            elif request_id == "audio":
                muted = payload.get("mute")
                if isinstance(muted, bool):
                    state.muted = muted
            elif request_id == "power":
                raw_state = str(payload.get("state") or "").strip() or None
                state.power_state = raw_state
                state.power_on = _power_on(raw_state)
            elif request_id == "app":
                state.current_app_id = str(payload.get("appId") or "").strip() or None
        return state
    finally:
        await websocket.close()


async def pair_lg_webos_client(
    ip: str,
    expected_certificate_sha256: str,
    *,
    timeout: float = 3.0,
    pairing_timeout: float = 45.0,
) -> LGWebOSPairResult:
    expected_pin = normalize_certificate_sha256(expected_certificate_sha256)
    endpoint = f"wss://{ip}:3001/"
    endpoint, actual_pin, websocket = await _open_pinned(ip, expected_pin, timeout)
    prompt_seen = False
    try:
        await websocket.send(json.dumps(_registration_message(None), separators=(",", ":")))
        response = await _recv_json(websocket, timeout)
        if response.get("type") == "registered":
            client_key = str((response.get("payload") or {}).get("client-key") or "")
            return LGWebOSPairResult(
                paired=bool(client_key), endpoint=endpoint,
                certificate_sha256=actual_pin, client_key=client_key or None,
            )
        if response.get("type") != "response" or not (response.get("payload") or {}).get("pairingType"):
            return LGWebOSPairResult(
                endpoint=endpoint, certificate_sha256=actual_pin,
                error=str(response.get("error") or "pairing_request_rejected"),
            )
        prompt_seen = True
        response = await _recv_json(websocket, pairing_timeout)
        if response.get("type") != "registered":
            return LGWebOSPairResult(
                endpoint=endpoint, certificate_sha256=actual_pin,
                prompt_seen=True,
                error=str(response.get("error") or "pairing_not_accepted"),
            )
        client_key = str((response.get("payload") or {}).get("client-key") or "")
        return LGWebOSPairResult(
            paired=bool(client_key), endpoint=endpoint,
            certificate_sha256=actual_pin, client_key=client_key or None,
            prompt_seen=True,
            error=None if client_key else "missing_client_key",
        )
    finally:
        await websocket.close()
