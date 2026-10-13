from __future__ import annotations

import asyncio
import math
import os
from pathlib import Path
from typing import Any

from kasa import Credentials, DeviceConfig, Discover, Module
from kasa.deviceconfig import DeviceConnectionParameters
from kasa.iot import IotDimmer, IotPlug
from kasa.protocols import IotProtocol
from kasa.transports import KlapTransportV2
from kasa.exceptions import AuthenticationError, KasaException, TimeoutError as KasaTimeoutError, UnsupportedDeviceError
from pydantic import BaseModel

from .control_authorization import ControlAuthorization, require_control_authorization
from .control_policy import assert_write_allowed

from .models import DeviceRecord


class KasaCredentialsNotConfigured(RuntimeError):
    pass


class KasaReadFailure(RuntimeError):
    def __init__(self, category: str, reason: str, message: str, *, code: str | None = None):
        self.stage: str | None = None
        self.category = category
        self.reason = reason
        self.message = message
        self.code = code
        super().__init__(message)

    def as_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "available": False,
            "category": self.category,
            "reason": self.reason,
            "message": self.message,
        }
        if self.stage:
            payload['stage'] = self.stage
        if self.code:
            payload["code"] = self.code
        return payload


class KasaCredentialStatus(BaseModel):
    configured: bool
    username_configured: bool
    password_configured: bool
    source: str


class KasaState(BaseModel):
    device_id: str
    device_name: str
    alias: str | None = None
    model: str | None = None
    is_on: bool
    brightness: int | None = None
    read_only: bool = True


class KasaWriteResult(BaseModel):
    adapter_id: str = "kasa-local"
    operation: str
    executed: bool = False
    method: str
    state: KasaState | None = None


def kasa_write_enabled() -> bool:
    return os.environ.get("IOT_DISCOVERY_KASA_WRITE_ENABLED", "0").strip().lower() in {
        "1", "true", "yes", "on"
    }


def _read_secret(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""


def _credential_values() -> tuple[str, str, str]:
    credentials_dir = os.environ.get("CREDENTIALS_DIRECTORY", "").strip()
    if credentials_dir:
        base = Path(credentials_dir)
        username_path = base / "kasa_username"
        password_path = base / "kasa_password"
        if username_path.exists() or password_path.exists():
            return _read_secret(username_path), _read_secret(password_path), "systemd_credentials"

    username_file = os.environ.get("IOT_DISCOVERY_KASA_USERNAME_FILE", "").strip()
    password_file = os.environ.get("IOT_DISCOVERY_KASA_PASSWORD_FILE", "").strip()
    if username_file or password_file:
        username = _read_secret(Path(username_file)) if username_file else ""
        password = _read_secret(Path(password_file)) if password_file else ""
        return username, password, "files"

    username = os.environ.get("IOT_DISCOVERY_KASA_USERNAME", "")
    password = os.environ.get("IOT_DISCOVERY_KASA_PASSWORD", "")
    source = "environment" if username or password else "none"
    return username, password, source


def current_kasa_credential_status() -> KasaCredentialStatus:
    username, password, source = _credential_values()
    return KasaCredentialStatus(
        configured=bool(username and password),
        username_configured=bool(username),
        password_configured=bool(password),
        source=source,
    )


def _credentials_from_provider() -> Credentials:
    username, password, _source = _credential_values()
    if not username or not password:
        raise KasaCredentialsNotConfigured("Kasa credentials are not configured")
    return Credentials(username=username, password=password)


def _brightness_from_device(device: object) -> int | None:
    features = getattr(device, "features", {})
    if isinstance(features, dict):
        feature = features.get("brightness")
        value: Any = getattr(feature, "value", None) if feature is not None else None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)

    sys_info = getattr(device, "sys_info", {})
    if isinstance(sys_info, dict):
        value = sys_info.get("brightness")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
    return None


def _alias_from_device(device: object) -> str | None:
    value = getattr(device, "alias", None)
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _classify_library_failure(exc: KasaException) -> KasaReadFailure:
    error_code = getattr(exc, "error_code", None)
    code = getattr(error_code, "name", None) if error_code is not None else None
    if isinstance(exc, AuthenticationError):
        return KasaReadFailure(
            "authentication",
            "authentication_failed",
            "Kasa device authentication failed.",
            code=code,
        )
    if isinstance(exc, KasaTimeoutError):
        return KasaReadFailure("timeout", "device_timeout", "Kasa device state request timed out.", code=code)
    if isinstance(exc, UnsupportedDeviceError):
        return KasaReadFailure("unsupported_device", "unsupported_device", "Kasa device is not supported by this runtime.", code=code)
    if "connection" in type(exc).__name__.lower():
        return KasaReadFailure("connection", "connection_failed", "Kasa device connection failed.", code=code)
    return KasaReadFailure("protocol", "protocol_error", "Kasa protocol request failed.", code=code)


def _safe_library_failure(exc: KasaException, *, stage: str | None = None) -> KasaReadFailure:
    failure = _classify_library_failure(exc)
    failure.stage = stage
    return failure


def _connection_metadata(device: object) -> dict[str, Any]:
    config = getattr(device, "config", None)
    to_dict = getattr(config, "to_dict", None)
    if not callable(to_dict):
        return {}
    data = to_dict()
    connection = data.get("connection_type", {}) if isinstance(data, dict) else {}
    return dict(connection) if isinstance(connection, dict) else {}


def _registry_connection_metadata(device: DeviceRecord) -> dict[str, Any]:
    kasa = device.metadata.get("kasa", {}) if isinstance(device.metadata, dict) else {}
    if not isinstance(kasa, dict):
        return {}
    connection = kasa.get("connection_type", {})
    return dict(connection) if isinstance(connection, dict) else {}


def _requires_klap_v2(connection: dict[str, Any]) -> bool:
    family = str(connection.get("device_family", "") or "")
    encryption = str(connection.get("encryption_type", "") or "").upper()
    try:
        login_version = int(connection.get("login_version") or 0)
    except (TypeError, ValueError):
        login_version = 0
    return family.startswith("IOT.") and encryption == "KLAP" and login_version >= 2


def _build_klap_v2_device(
    host: str,
    credentials: Credentials,
    timeout_seconds: int,
    connection: dict[str, Any],
    *,
    dimmer: bool = False,
) -> IotPlug | IotDimmer:
    params = DeviceConnectionParameters.from_values(
        device_family=str(connection["device_family"]),
        encryption_type=str(connection["encryption_type"]),
        login_version=int(connection.get("login_version") or 2),
        https=bool(connection.get("https", False)),
        http_port=int(connection["http_port"]) if connection.get("http_port") is not None else None,
    )
    config = DeviceConfig(
        host=host,
        timeout=timeout_seconds,
        credentials=credentials,
        connection_type=params,
    )
    protocol = IotProtocol(transport=KlapTransportV2(config=config))
    device_type = IotDimmer if dimmer else IotPlug
    return device_type(host, config=config, protocol=protocol)


def _state_from_sysinfo(device: DeviceRecord, sysinfo: dict[str, Any]) -> KasaState:
    brightness = sysinfo.get("brightness")
    try:
        normalized_brightness = int(brightness) if brightness is not None else None
    except (TypeError, ValueError):
        normalized_brightness = None
    return KasaState(
        device_id=device.id,
        device_name=device.display_name,
        alias=str(sysinfo.get("alias") or "") or None,
        model=str(sysinfo.get("model") or device.model or "") or None,
        is_on=bool(sysinfo.get("relay_state", 0)),
        brightness=normalized_brightness,
    )


async def _open_verified_klap_v2_basic(device: DeviceRecord, timeout: float = 3.0) -> IotPlug:
    credentials = _credentials_from_provider()
    ipv4 = sorted(value for value in device.ip_addresses if ":" not in value)
    if not ipv4:
        raise ValueError("Device has no IPv4 address")
    expected_macs = {value.lower() for value in device.mac_addresses}
    timeout_seconds = max(1, int(math.ceil(timeout)))
    try:
        fresh_connection: dict[str, Any] = {}
        for attempt in range(3):
            probe, fresh_connection = await _discover_verified_target(
                ipv4[0], expected_macs, timeout_seconds
            )
            try:
                await probe.protocol.close()
            except Exception:
                pass
            if _requires_klap_v2(fresh_connection):
                break
            if attempt < 2:
                await asyncio.sleep(0.15)
        else:
            raise KasaReadFailure(
                "protocol", "transport_changed",
                "Kasa device persistently reports a transport other than the expected KLAP-v2 transport.",
            )
        return _build_klap_v2_device(
            ipv4[0], credentials, timeout_seconds, fresh_connection, dimmer=False
        )
    except KasaReadFailure:
        raise
    except KasaException as exc:
        raise _safe_library_failure(exc) from exc
    except OSError as exc:
        raise KasaReadFailure(
            "connection", "connection_failed", "Kasa device connection failed."
        ) from exc
    except Exception as exc:
        raise KasaReadFailure(
            "internal", "unexpected_runtime_error",
            "Kasa runtime hit an unexpected error.", code=type(exc).__name__,
        ) from exc


async def _read_verified_klap_v2_sysinfo(
    device: DeviceRecord, timeout: float = 3.0,
) -> dict[str, Any]:
    kasa_device = await _open_verified_klap_v2_basic(device, timeout=timeout)
    try:
        return await kasa_device._query_helper("system", "get_sysinfo")
    except KasaException as exc:
        raise _safe_library_failure(exc) from exc
    finally:
        try:
            await kasa_device.protocol.close()
        except Exception:
            pass


async def _execute_verified_klap_v2_raw(
    device: DeviceRecord, method: str, parameters: dict[str, Any], timeout: float = 3.0,
) -> KasaState:
    kasa_device = await _open_verified_klap_v2_basic(device, timeout=timeout)
    try:
        if method == "set_brightness":
            await kasa_device._query_helper(
                "smartlife.iot.dimmer", "set_brightness",
                {"brightness": int(parameters["brightness"])},
            )
        elif method in {"turn_on", "turn_off"}:
            await kasa_device._query_helper(
                "system", "set_relay_state",
                {"state": 1 if method == "turn_on" else 0},
            )
        else:
            raise ValueError(f"Kasa raw KLAP-v2 write method is not allowlisted: {method}")
    except KasaException as exc:
        raise _safe_library_failure(exc) from exc
    finally:
        try:
            await kasa_device.protocol.close()
        except Exception:
            pass
    last_error: KasaReadFailure | None = None
    for attempt in range(4):
        try:
            sysinfo = await _read_verified_klap_v2_sysinfo(device, timeout=timeout)
            return _state_from_sysinfo(device, sysinfo)
        except KasaReadFailure as exc:
            last_error = exc
            if attempt < 3:
                await asyncio.sleep(0.15)
    assert last_error is not None
    raise last_error


async def _discover_verified_target(
    host: str,
    expected_macs: set[str],
    timeout_seconds: int,
) -> tuple[object, dict[str, Any]]:
    discovered = await Discover.discover_single(
        host,
        discovery_timeout=timeout_seconds,
        timeout=timeout_seconds,
    )
    if discovered is None:
        raise KasaReadFailure("connection", "no_response", "Kasa device did not respond.")
    found_mac = str(getattr(discovered, "mac", "") or "").lower()
    if expected_macs and (not found_mac or found_mac not in expected_macs):
        try:
            await discovered.protocol.close()
        except Exception:
            pass
        raise KasaReadFailure(
            "identity",
            "identity_mismatch",
            "Kasa device identity did not match the registry record.",
        )
    return discovered, _connection_metadata(discovered)


async def _open_verified_kasa_device(device: DeviceRecord, timeout: float = 3.0):
    credentials = _credentials_from_provider()
    if "kasa.local" not in device.capabilities:
        raise ValueError("Device is not a verified Kasa target")
    ipv4 = sorted(value for value in device.ip_addresses if ":" not in value)
    if not ipv4:
        raise ValueError("Device has no IPv4 address")
    expected_macs = {value.lower() for value in device.mac_addresses}
    timeout_seconds = max(1, int(math.ceil(timeout)))
    kasa_device = None
    stage = 'discovery'
    try:
        # Resolve the protocol fresh for every operation. Discovery metadata in the
        # registry is observational and may change across scans; it must not pin
        # the command path to a stale transport.
        kasa_device = await Discover.discover_single(
            ipv4[0], discovery_timeout=timeout_seconds,
            timeout=timeout_seconds, credentials=credentials,
        )
        if kasa_device is None:
            raise KasaReadFailure("connection", "no_response", "Kasa device did not respond.")
        found_mac = str(getattr(kasa_device, "mac", "") or "").lower()
        if expected_macs and (not found_mac or found_mac not in expected_macs):
            raise KasaReadFailure(
                "identity", "identity_mismatch",
                "Kasa device identity did not match the registry record.",
            )
        # python-kasa 0.10.2 maps every IOT.KLAP advertisement to v1.
        # Some IOT devices explicitly advertise login_version=2; honor only
        # fresh identity-verified metadata, never a cached registry transport.
        connection = _connection_metadata(kasa_device)
        if _requires_klap_v2(connection):
            probe = kasa_device
            kasa_device = None
            try:
                await probe.protocol.close()
            except Exception:
                pass
            kasa_device = _build_klap_v2_device(
                ipv4[0], credentials, timeout_seconds, connection,
                dimmer='kasa.dimmer' in device.capabilities,
            )
        stage = 'initial_state'
        await kasa_device.update()
        return kasa_device
    except asyncio.CancelledError:
        if kasa_device is not None:
            try:
                await kasa_device.protocol.close()
            except Exception:
                pass
        raise
    except KasaReadFailure:
        if kasa_device is not None:
            try:
                await kasa_device.protocol.close()
            except Exception:
                pass
        raise
    except KasaException as exc:
        if kasa_device is not None:
            try:
                await kasa_device.protocol.close()
            except Exception:
                pass
        raise _safe_library_failure(exc, stage=stage) from exc
    except OSError as exc:
        if kasa_device is not None:
            try:
                await kasa_device.protocol.close()
            except Exception:
                pass
        raise KasaReadFailure("connection", "connection_failed", "Kasa device connection failed.") from exc
    except Exception as exc:
        if kasa_device is not None:
            try:
                await kasa_device.protocol.close()
            except Exception:
                pass
        raise KasaReadFailure(
            "internal", "unexpected_runtime_error",
            "Kasa runtime hit an unexpected error.", code=type(exc).__name__,
        ) from exc


async def read_kasa_state(device: DeviceRecord, timeout: float = 3.0) -> KasaState:
    kasa_device = await _open_verified_kasa_device(device, timeout=timeout)
    try:
        return KasaState(
            device_id=device.id,
            device_name=device.display_name,
            alias=_alias_from_device(kasa_device),
            model=str(getattr(kasa_device, "model", "") or device.model or "") or None,
            is_on=bool(kasa_device.is_on),
            brightness=_brightness_from_device(kasa_device),
        )
    finally:
        try:
            await kasa_device.protocol.close()
        except Exception:
            pass


def _require_kasa_authorization(
    authorization: ControlAuthorization, device: DeviceRecord, operation: str,
) -> None:
    if authorization.device_id != device.id:
        raise PermissionError("Control authorization is bound to a different device.")
    if authorization.adapter_id != "kasa-local":
        raise PermissionError("Control authorization is bound to a different adapter.")
    if authorization.operation != operation:
        raise PermissionError("Control authorization is bound to a different operation.")
    require_control_authorization(authorization)


async def execute_kasa_command(
    device: DeviceRecord,
    operation: str,
    parameters: dict[str, Any] | None = None,
    *,
    authorization: ControlAuthorization,
    timeout: float = 3.0,
) -> KasaWriteResult:
    _require_kasa_authorization(authorization, device, operation)
    assert_write_allowed("kasa-local", operation, device.id)
    if not kasa_write_enabled():
        raise PermissionError("Kasa physical writes are disabled by provider gate.")

    from .commands import plan_device_command

    plan = plan_device_command(device, operation, parameters or {})
    if plan.adapter_id != "kasa-local":
        raise ValueError("The planned command is not handled by the Kasa local adapter")
    method = str(plan.transport_details.get("method") or "")
    allowed_methods = {"turn_on", "turn_off", "set_brightness"}
    if method not in allowed_methods:
        raise ValueError(f"Kasa write method is not allowlisted: {method}")

    kasa_device = await _open_verified_kasa_device(device, timeout=timeout)
    try:
        if method == "set_brightness":
            light = getattr(kasa_device, "modules", {}).get(Module.Light)
            if light is None or not light.has_feature("brightness"):
                raise RuntimeError("Kasa device does not expose a brightness-capable Light module")
            action = getattr(light, "set_brightness", None)
        else:
            action = getattr(kasa_device, method, None)
        if not callable(action):
            raise RuntimeError(f"Kasa device does not support required method: {method}")
        stage = 'write'
        try:
            if method == "set_brightness":
                await action(int(plan.parameters["brightness"]))
            else:
                await action()
            stage = 'state_confirmation'
            await kasa_device.update()
        except KasaException as exc:
            raise _safe_library_failure(exc, stage=stage) from exc
        state = KasaState(
            device_id=device.id,
            device_name=device.display_name,
            alias=_alias_from_device(kasa_device),
            model=str(getattr(kasa_device, "model", "") or device.model or "") or None,
            is_on=bool(kasa_device.is_on),
            brightness=_brightness_from_device(kasa_device),
        )
        return KasaWriteResult(
            operation=operation, executed=True, method=method, state=state
        )
    finally:
        try:
            await kasa_device.protocol.close()
        except Exception:
            pass
