from __future__ import annotations

import ipaddress
import time
from typing import Callable

from pydantic import BaseModel

from .camera_access_verification import _local_ip_addresses
from .camera_credentials import CameraCredentialMaterial
from .camera_stream_authorization import CameraStreamExecutionIntent
from .camera_stream_engine import (
    CameraStreamSessionSpec,
    GStreamerCameraSession,
)
from .models import DeviceRecord
from .rtsp_sdp_metadata import RTSPProfileDescription


class BoundedCameraStreamExecutionResult(BaseModel):
    status: str
    device_id: str
    profile_token: str
    codec: str
    stream_path: str
    stream_port: int
    target_media_buffers: int
    media_buffers_received: int
    media_bytes_received: int
    elapsed_seconds: float
    playback_performed: bool
    stream_fetch_performed: bool
    bounded_execution: bool = True
    session_closed: bool = True
    session_credentials_cleared: bool = True
    raw_media_exposed: bool = False
    credentials_exposed: bool = False
    control_supported: bool = False
    device_mutation_performed: bool = False
    basic_auth_requests_blocked: int = 0
    pause_requests_blocked: int = 0


def _single_execution_host(device: DeviceRecord) -> str:
    addresses = sorted(set(_local_ip_addresses(device)))
    if len(addresses) != 1:
        raise ValueError(
            "Bounded camera stream execution requires exactly one "
            "registry-bound local IP address."
        )
    return str(ipaddress.ip_address(addresses[0]))


def _rtsp_authority(host: str, port: int) -> str:
    address = ipaddress.ip_address(host)
    rendered = f"[{address}]" if address.version == 6 else str(address)
    return f"{rendered}:{port}"


def build_camera_stream_session_spec(
    device: DeviceRecord,
    profile: RTSPProfileDescription,
    intent: CameraStreamExecutionIntent,
    *,
    latency_ms: int,
) -> CameraStreamSessionSpec:
    if device.id != intent.device_id:
        raise ValueError(
            "Camera execution device no longer matches the prepared intent."
        )
    if profile.profile_token != intent.profile_token:
        raise ValueError(
            "Camera execution profile no longer matches the prepared intent."
        )
    if profile.stream_path != intent.stream_path:
        raise ValueError(
            "Camera execution stream path no longer matches the prepared intent."
        )
    if profile.stream_port != intent.stream_port:
        raise ValueError(
            "Camera execution stream port no longer matches the prepared intent."
        )
    if not profile.digest_auth_used:
        raise ValueError(
            "Camera execution requires a Digest-authenticated RTSP profile."
        )
    host = _single_execution_host(device)
    uri = (
        f"rtsp://{_rtsp_authority(host, intent.stream_port)}"
        f"{intent.stream_path}"
    )

    return CameraStreamSessionSpec(
        profile_token=intent.profile_token,
        codec=intent.codec,
        stream_uri=uri,
        stream_path=intent.stream_path,
        stream_port=intent.stream_port,
        digest_auth_verified=True,
        latency_ms=latency_ms,
    )


def execute_bounded_camera_stream(
    spec: CameraStreamSessionSpec,
    *,
    device_id: str,
    credentials: CameraCredentialMaterial,
    target_media_buffers: int,
    max_seconds: float,
    session_factory: Callable[..., GStreamerCameraSession] = (
        GStreamerCameraSession
    ),
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> BoundedCameraStreamExecutionResult:
    if target_media_buffers < 1 or target_media_buffers > 30:
        raise ValueError(
            "target_media_buffers must be between 1 and 30"
        )
    if max_seconds < 0.5 or max_seconds > 10.0:
        raise ValueError(
            "max_seconds must be between 0.5 and 10.0"
        )

    if credentials.device_id != device_id:
        raise ValueError(
            "Camera credential material is bound to a different device."
        )

    session = session_factory(
        spec,
        username=credentials.username,
        password=credentials.password,
    )
    started_at = clock()
    playback_performed = False
    final_snapshot = None

    try:
        session.start()
        playback_performed = True
        deadline = started_at + max_seconds

        while clock() < deadline:
            snapshot = session.snapshot()
            if snapshot.media_buffers_received >= target_media_buffers:
                break
            sleep(0.05)
    finally:
        session.close()
        final_snapshot = session.snapshot()

    assert final_snapshot is not None

    elapsed = max(0.0, clock() - started_at)
    media_observed = final_snapshot.media_buffers_received > 0
    target_reached = (
        final_snapshot.media_buffers_received >= target_media_buffers
    )

    return BoundedCameraStreamExecutionResult(
        status="media_observed" if target_reached else "timeout",
        device_id=device_id,
        profile_token=final_snapshot.profile_token,
        codec=final_snapshot.codec,
        stream_path=final_snapshot.stream_path,
        stream_port=final_snapshot.stream_port,
        target_media_buffers=target_media_buffers,
        media_buffers_received=final_snapshot.media_buffers_received,
        media_bytes_received=final_snapshot.media_bytes_received,
        elapsed_seconds=round(elapsed, 3),
        playback_performed=playback_performed,
        stream_fetch_performed=media_observed,
        session_closed=final_snapshot.state == "closed",
        session_credentials_cleared=(
            not final_snapshot.credentials_configured
        ),
        basic_auth_requests_blocked=(
            final_snapshot.basic_auth_requests_blocked
        ),
        pause_requests_blocked=(
            final_snapshot.pause_requests_blocked
        ),
    )
