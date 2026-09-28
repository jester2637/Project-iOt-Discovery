from __future__ import annotations

import hashlib
import ssl
from typing import Any

import httpx
import websockets
from pydantic import BaseModel

from .adapter_probes import AdapterProbeResult, ProbeStatus
from .models import DeviceRecord


class SamsungTVInfoState(BaseModel):
    adapter_id: str = "samsung-tv-websocket"
    read_only: bool = True
    verified: bool = False
    endpoint: str | None = None
    power_on: bool | None = None
    token_auth_supported: bool | None = None
    model_name: str | None = None
    os: str | None = None
    error: str | None = None


class LGWebOSEndpointState(BaseModel):
    adapter_id: str = "lg-webos-ssap"
    read_only: bool = True
    verified: bool = False
    endpoint: str | None = None
    certificate_sha256: str | None = None
    authorization_required: bool = True
    registration_sent: bool = False
    pairing_attempted: bool = False
    error: str | None = None


def _text(device: DeviceRecord) -> str:
    values = [device.display_name, device.vendor or "", device.model or "", device.device_type or ""]
    return " ".join(values).lower()


def _ipv4(device: DeviceRecord) -> list[str]:
    return sorted(value for value in device.ip_addresses if ":" not in value)


def _bool_text(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    raw = str(value or "").strip().lower()
    if raw in {"1", "true", "on", "yes"}:
        return True
    if raw in {"0", "false", "off", "no", "standby"}:
        return False
    return None


async def _fetch_samsung_info(ip: str, timeout: float) -> tuple[str, dict[str, Any]]:
    attempts = [
        (f"http://{ip}:8001/api/v2/", True),
        (f"https://{ip}:8002/api/v2/", False),
    ]
    last_error: Exception | None = None
    for url, verify in attempts:
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, verify=verify) as client:
                response = await client.get(url)
                response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError("Samsung TV info response is not an object")
            return url, payload
        except Exception as exc:
            last_error = exc
    assert last_error is not None
    raise last_error


async def read_samsung_tv_state(device: DeviceRecord, timeout: float = 3.0) -> SamsungTVInfoState:
    if "samsung" not in _text(device):
        return SamsungTVInfoState(error="vendor_fingerprint_mismatch")
    addresses = _ipv4(device)
    if not addresses:
        return SamsungTVInfoState(error="missing_ipv4")
    try:
        endpoint, payload = await _fetch_samsung_info(addresses[0], timeout)
    except Exception as exc:
        return SamsungTVInfoState(error=type(exc).__name__)
    info = payload.get("device", {})
    if not isinstance(info, dict):
        info = {}
    verified = str(info.get("type") or payload.get("type") or "").lower() == "samsung smarttv" or "samsung" in str(info.get("description") or "").lower()
    return SamsungTVInfoState(
        verified=verified,
        endpoint=endpoint,
        power_on=_bool_text(info.get("PowerState")),
        token_auth_supported=_bool_text(info.get("TokenAuthSupport")),
        model_name=str(info.get("modelName") or info.get("model") or "").strip() or None,
        os=str(info.get("OS") or "").strip() or None,
    )


async def probe_samsung_tv(device: DeviceRecord, timeout: float = 3.0) -> AdapterProbeResult:
    state = await read_samsung_tv_state(device, timeout=timeout)
    if not state.verified:
        return AdapterProbeResult(
            adapter_id="samsung-tv-websocket",
            status=ProbeStatus.UNAVAILABLE,
            evidence=["vendor:samsung", "read_only:http_api_v2"],
            details={"error_type": state.error or "unverified_response"},
        )
    return AdapterProbeResult(
        adapter_id="samsung-tv-websocket",
        status=ProbeStatus.VERIFIED,
        endpoint=state.endpoint,
        evidence=["vendor:samsung", "http_get:api_v2", "identity:samsung_smarttv"],
        details={
            "power_on": state.power_on,
            "token_auth_supported": state.token_auth_supported,
            "model_name": state.model_name,
            "os": state.os,
            "authorization_attempted": False,
        },
    )


async def read_lg_webos_endpoint(device: DeviceRecord, timeout: float = 3.0) -> LGWebOSEndpointState:
    text = _text(device)
    if "webos" not in text and "lg" not in text:
        return LGWebOSEndpointState(error="vendor_fingerprint_mismatch")
    addresses = _ipv4(device)
    if not addresses:
        return LGWebOSEndpointState(error="missing_ipv4")
    endpoint = f"wss://{addresses[0]}:3001/"
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        async with websockets.connect(
            endpoint, ssl=context, open_timeout=timeout, close_timeout=1.0
        ) as websocket:
            ssl_object = websocket.transport.get_extra_info("ssl_object")
            certificate = ssl_object.getpeercert(binary_form=True) if ssl_object else None
            fingerprint = hashlib.sha256(certificate).hexdigest() if certificate else None
            return LGWebOSEndpointState(
                verified=True,
                endpoint=endpoint,
                certificate_sha256=fingerprint,
            )
    except Exception as exc:
        return LGWebOSEndpointState(endpoint=endpoint, error=type(exc).__name__)


async def probe_lg_webos(device: DeviceRecord, timeout: float = 3.0) -> AdapterProbeResult:
    state = await read_lg_webos_endpoint(device, timeout=timeout)
    if not state.verified:
        return AdapterProbeResult(
            adapter_id="lg-webos-ssap",
            status=ProbeStatus.UNAVAILABLE,
            evidence=["vendor:lg_webos", "read_only:wss_handshake"],
            details={"error_type": state.error or "unverified_endpoint"},
        )
    return AdapterProbeResult(
        adapter_id="lg-webos-ssap",
        status=ProbeStatus.VERIFIED,
        endpoint=state.endpoint,
        evidence=["vendor:lg_webos", "wss:handshake", "tls:certificate_fingerprint"],
        details={
            "certificate_sha256": state.certificate_sha256,
            "authorization_required": True,
            "registration_sent": False,
            "pairing_attempted": False,
        },
    )
