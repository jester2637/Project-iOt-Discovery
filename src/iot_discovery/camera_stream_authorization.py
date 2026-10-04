from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from pydantic import BaseModel, Field

from .camera_access_verification import _local_ip_addresses
from .models import DeviceRecord
from .rtsp_sdp_metadata import RTSPProfileDescription


CAMERA_STREAM_PERMIT_HEADER = "X-IOT-Camera-Stream-Permit"


_SUPPORTED_VIDEO_CODECS = {
    "H264": "H264",
    "H265": "H265",
    "HEVC": "H265",
    "JPEG": "JPEG",
    "MJPEG": "JPEG",
}


def _csv_env(name: str) -> set[str]:
    return {
        item.strip()
        for item in os.environ.get(name, "").split(",")
        if item.strip()
    }


def _bounded_int(
    name: str,
    default: int,
    low: int,
    high: int,
) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        value = default
    return max(low, min(high, value))


def _iso_timestamp(epoch_seconds: float) -> str:
    return (
        datetime.fromtimestamp(epoch_seconds, tz=timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


class CameraStreamExecutionPolicy(BaseModel):
    enabled: bool = False
    playback_enabled: bool = False
    allowed_devices: set[str] = Field(default_factory=set)
    allowed_profiles: set[str] = Field(default_factory=set)
    permit_ttl_seconds: int = 20
    maximum_permit_ttl_seconds: int = 30
    operator_session_required: bool = True
    csrf_required: bool = True
    single_use_permits: bool = True
    memory_only_permits: bool = True
    restart_invalidates_permits: bool = True
    playback_surface_exposed: bool = True
    bounded_execution_seconds: int = 3
    target_media_buffers: int = 3
    latency_ms: int = 150
    reason: str


def current_stream_execution_policy() -> CameraStreamExecutionPolicy:
    enabled = (
        os.environ.get(
            "IOT_DISCOVERY_CAMERA_STREAM_EXECUTION_ENABLED",
            "0",
        )
        == "1"
    )
    playback_enabled = (
        os.environ.get(
            "IOT_DISCOVERY_CAMERA_STREAM_PLAYBACK_ENABLED",
            "0",
        )
        == "1"
    )
    allowed_devices = _csv_env(
        "IOT_DISCOVERY_CAMERA_STREAM_EXECUTION_DEVICES"
    )
    allowed_profiles = _csv_env(
        "IOT_DISCOVERY_CAMERA_STREAM_EXECUTION_PROFILES"
    )
    ttl = _bounded_int(
        "IOT_DISCOVERY_CAMERA_STREAM_PERMIT_TTL",
        20,
        5,
        30,
    )
    bounded_seconds = _bounded_int(
        "IOT_DISCOVERY_CAMERA_STREAM_BOUNDED_SECONDS",
        3,
        1,
        10,
    )
    target_buffers = _bounded_int(
        "IOT_DISCOVERY_CAMERA_STREAM_TARGET_BUFFERS",
        3,
        1,
        30,
    )
    latency_ms = _bounded_int(
        "IOT_DISCOVERY_CAMERA_STREAM_LATENCY_MS",
        150,
        50,
        1000,
    )

    if not enabled:
        reason = "Camera stream execution is disabled by default."
    elif not allowed_devices:
        reason = (
            "Camera stream execution is enabled, but no devices are allowed."
        )
    elif not allowed_profiles:
        reason = (
            "Camera stream execution is enabled, but no profiles are allowed."
        )
    else:
        reason = (
            "Camera stream execution preparation is enabled for explicitly "
            "allowed devices and profiles."
        )

    return CameraStreamExecutionPolicy(
        enabled=enabled,
        playback_enabled=playback_enabled,
        allowed_devices=allowed_devices,
        allowed_profiles=allowed_profiles,
        permit_ttl_seconds=ttl,
        bounded_execution_seconds=bounded_seconds,
        target_media_buffers=target_buffers,
        latency_ms=latency_ms,
        reason=reason,
    )


class CameraStreamExecutionIntent(BaseModel):
    device_id: str
    profile_token: str
    codec: str
    stream_path: str
    stream_port: int
    registry_ip_fingerprint: str
    intent_fingerprint: str


class IssuedCameraStreamPermit(BaseModel):
    permit: str
    device_id: str
    profile_token: str
    codec: str
    stream_path: str
    stream_port: int
    intent_fingerprint: str
    expires_at: str
    ttl_seconds: int
    single_use: bool = True
    memory_only: bool = True
    playback_performed: bool = False
    stream_fetch_performed: bool = False


class ConsumedCameraStreamPermit(BaseModel):
    allowed: bool = True
    device_id: str
    profile_token: str
    codec: str
    stream_path: str
    stream_port: int
    intent_fingerprint: str
    single_use_consumed: bool = True
    playback_performed: bool = False
    stream_fetch_performed: bool = False


def _registry_ip_fingerprint(device: DeviceRecord) -> str:
    normalized: list[str] = []
    for raw in _local_ip_addresses(device):
        try:
            normalized.append(str(ipaddress.ip_address(raw)))
        except ValueError:
            continue
    normalized.sort()
    if not normalized:
        raise ValueError(
            "Camera stream execution requires at least one registry-bound "
            "local IP address."
        )
    payload = json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _intent_material(
    *,
    device_id: str,
    profile_token: str,
    codec: str,
    stream_path: str,
    stream_port: int,
    registry_ip_fingerprint: str,
) -> dict[str, object]:
    return {
        "device_id": device_id,
        "profile_token": profile_token,
        "codec": codec,
        "stream_path": stream_path,
        "stream_port": stream_port,
        "registry_ip_fingerprint": registry_ip_fingerprint,
    }


def _intent_fingerprint_from_material(
    material: dict[str, object],
) -> str:
    encoded = json.dumps(
        material,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_stream_execution_intent(
    device: DeviceRecord,
    profile: RTSPProfileDescription,
) -> CameraStreamExecutionIntent:
    if profile.status != "available":
        raise ValueError(
            "Camera stream execution intent requires an available RTSP profile."
        )
    if not profile.stream_path or not profile.stream_port:
        raise ValueError(
            "Camera stream execution intent requires a sanitized stream path "
            "and port."
        )
    if not profile.digest_auth_used:
        raise ValueError(
            "Camera stream execution intent requires a Digest-authenticated "
            "RTSP profile."
        )

    video_codecs = {
        _SUPPORTED_VIDEO_CODECS[track.codec.upper()]
        for track in profile.tracks
        if track.media == "video"
        and track.codec
        and track.codec.upper() in _SUPPORTED_VIDEO_CODECS
    }
    if len(video_codecs) != 1:
        raise ValueError(
            "Camera stream execution intent requires exactly one supported "
            "video codec."
        )

    codec = next(iter(video_codecs))
    ip_fingerprint = _registry_ip_fingerprint(device)
    material = _intent_material(
        device_id=device.id,
        profile_token=profile.profile_token,
        codec=codec,
        stream_path=profile.stream_path,
        stream_port=profile.stream_port,
        registry_ip_fingerprint=ip_fingerprint,
    )

    return CameraStreamExecutionIntent(
        **material,
        intent_fingerprint=_intent_fingerprint_from_material(material),
    )


def require_stream_execution_policy(
    device_id: str,
    profile_token: str,
) -> CameraStreamExecutionPolicy:
    policy = current_stream_execution_policy()

    reasons: list[str] = []
    if not policy.enabled:
        reasons.append(policy.reason)
    if policy.enabled and device_id not in policy.allowed_devices:
        reasons.append(
            f"Camera is not enabled for stream execution: {device_id}"
        )
    if policy.enabled and profile_token not in policy.allowed_profiles:
        reasons.append(
            f"Camera profile is not enabled for stream execution: "
            f"{profile_token}"
        )

    if reasons:
        raise PermissionError("; ".join(reasons))

    return policy


def require_stream_playback_policy(
    device_id: str,
    profile_token: str,
) -> CameraStreamExecutionPolicy:
    policy = require_stream_execution_policy(
        device_id,
        profile_token,
    )
    if not policy.playback_enabled:
        raise PermissionError(
            "Camera stream playback is disabled by default."
        )
    return policy


@dataclass(frozen=True)
class _PermitRecord:
    intent_fingerprint: str
    operator_binding: str
    expires_at: float


class CameraStreamPermitStore:
    def __init__(
        self,
        *,
        max_active: int = 128,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._max_active = max_active
        self._clock = clock
        self._records: dict[str, _PermitRecord] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _digest(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def _prune_locked(self, now: float) -> None:
        expired = [
            key
            for key, record in self._records.items()
            if record.expires_at <= now
        ]
        for key in expired:
            self._records.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._records.clear()

    def active_count(self) -> int:
        now = self._clock()
        with self._lock:
            self._prune_locked(now)
            return len(self._records)

    def issue(
        self,
        intent: CameraStreamExecutionIntent,
        *,
        operator_cookie: str,
        ttl_seconds: int | None = None,
    ) -> IssuedCameraStreamPermit:
        if not operator_cookie:
            raise PermissionError(
                "An authenticated operator session is required."
            )

        policy = require_stream_execution_policy(
            intent.device_id,
            intent.profile_token,
        )
        ttl = (
            policy.permit_ttl_seconds
            if ttl_seconds is None
            else max(
                5,
                min(
                    policy.maximum_permit_ttl_seconds,
                    int(ttl_seconds),
                ),
            )
        )

        token = secrets.token_urlsafe(32)
        now = self._clock()
        expires_at = now + ttl
        token_digest = self._digest(token)
        operator_binding = self._digest(operator_cookie)

        record = _PermitRecord(
            intent_fingerprint=intent.intent_fingerprint,
            operator_binding=operator_binding,
            expires_at=expires_at,
        )

        with self._lock:
            self._prune_locked(now)
            if len(self._records) >= self._max_active:
                raise RuntimeError(
                    "Too many active camera stream execution permits."
                )
            self._records[token_digest] = record

        return IssuedCameraStreamPermit(
            permit=token,
            device_id=intent.device_id,
            profile_token=intent.profile_token,
            codec=intent.codec,
            stream_path=intent.stream_path,
            stream_port=intent.stream_port,
            intent_fingerprint=intent.intent_fingerprint,
            expires_at=_iso_timestamp(expires_at),
            ttl_seconds=ttl,
        )

    def consume(
        self,
        permit: str | None,
        intent: CameraStreamExecutionIntent,
        *,
        operator_cookie: str | None,
    ) -> ConsumedCameraStreamPermit:
        if not permit or not operator_cookie:
            raise PermissionError(
                "A prepared single-use camera stream permit and operator "
                "session are required."
            )

        now = self._clock()
        token_digest = self._digest(permit)

        with self._lock:
            self._prune_locked(now)
            record = self._records.pop(token_digest, None)

        if record is None:
            raise PermissionError(
                "Camera stream permit is invalid, expired, or already used."
            )
        if record.expires_at <= now:
            raise PermissionError("Camera stream permit has expired.")
        if not hmac.compare_digest(
            record.operator_binding,
            self._digest(operator_cookie),
        ):
            raise PermissionError(
                "Camera stream permit operator binding does not match."
            )
        if not hmac.compare_digest(
            record.intent_fingerprint,
            intent.intent_fingerprint,
        ):
            raise PermissionError(
                "Camera stream permit no longer matches the prepared intent."
            )

        require_stream_execution_policy(
            intent.device_id,
            intent.profile_token,
        )

        return ConsumedCameraStreamPermit(
            device_id=intent.device_id,
            profile_token=intent.profile_token,
            codec=intent.codec,
            stream_path=intent.stream_path,
            stream_port=intent.stream_port,
            intent_fingerprint=intent.intent_fingerprint,
        )
