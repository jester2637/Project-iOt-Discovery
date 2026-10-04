from __future__ import annotations

import importlib.util
import shutil
import subprocess
from typing import Literal

from pydantic import BaseModel, Field

from .models import DeviceRecord
from .rtsp_sdp_metadata import RTSPSDPMetadata, discover_rtsp_sdp_metadata


StreamReadinessStatus = Literal[
    "ready",
    "metadata_unavailable",
    "backend_unavailable",
    "unsafe_cli_only",
    "unsupported_codec",
]


class GStreamerBackendStatus(BaseModel):
    gst_inspect_path: str | None = None
    gst_launch_path: str | None = None
    version: str | None = None
    python_gi_present: bool = False
    python_gst_importable: bool = False
    rtspsrc_available: bool = False
    user_id_property_available: bool = False
    user_pw_property_available: bool = False
    protocols_property_available: bool = False
    latency_property_available: bool = False
    safe_in_memory_credentials_supported: bool = False
    cli_backend_detected: bool = False
    cli_credentials_allowed: bool = False
    shell_execution_allowed: bool = False
    playback_performed: bool = False
    credentials_used: bool = False


class StreamProfileReadiness(BaseModel):
    profile_token: str
    profile_name: str | None = None
    codecs: list[str] = Field(default_factory=list)
    required_elements: list[str] = Field(default_factory=list)
    missing_elements: list[str] = Field(default_factory=list)
    supported: bool = False
    tcp_only_planned: bool = True
    low_latency_planned: bool = True
    credentials_embedded_in_arguments: bool = False


class CameraStreamReadiness(BaseModel):
    device_id: str
    name: str
    status: StreamReadinessStatus
    backend: GStreamerBackendStatus
    profiles: list[StreamProfileReadiness] = Field(default_factory=list)
    metadata_status: str | None = None
    safe_in_memory_credentials_required: bool = True
    cli_credentials_allowed: bool = False
    shell_execution_allowed: bool = False
    tcp_only_planned: bool = True
    playback_performed: bool = False
    rtsp_setup_performed: bool = False
    rtsp_play_performed: bool = False
    media_packets_received: bool = False
    stream_fetch_performed: bool = False
    control_supported: bool = False
    device_mutation_performed: bool = False


_CODEC_ELEMENTS: dict[str, tuple[str, ...]] = {
    "H264": ("rtspsrc", "rtph264depay", "h264parse"),
    "H265": ("rtspsrc", "rtph265depay", "h265parse"),
    "HEVC": ("rtspsrc", "rtph265depay", "h265parse"),
    "JPEG": ("rtspsrc", "rtpjpegdepay"),
    "MJPEG": ("rtspsrc", "rtpjpegdepay"),
    "OPUS": ("rtspsrc", "rtpopusdepay"),
    "PCMU": ("rtspsrc", "rtppcmudepay"),
    "PCMA": ("rtspsrc", "rtppcmadepay"),
    "MPEG4-GENERIC": ("rtspsrc", "rtpmp4gdepay"),
}


def _gstreamer_version(gst_inspect_path: str | None) -> str | None:
    if not gst_inspect_path:
        return None
    try:
        result = subprocess.run(
            [gst_inspect_path, "--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2.0,
            check=False,
            shell=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    if result.returncode != 0:
        return None

    lines = [
        line.strip()
        for line in result.stdout.splitlines()
        if line.strip()
    ]
    return lines[0] if lines else None


def _gst_element_available(
    gst_inspect_path: str | None,
    element: str,
) -> bool:
    if not gst_inspect_path:
        return False
    try:
        result = subprocess.run(
            [gst_inspect_path, element],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
            check=False,
            shell=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _python_gst_capabilities() -> tuple[
    bool,
    bool,
    bool,
    bool,
    bool,
    bool,
]:
    if importlib.util.find_spec("gi") is None:
        return False, False, False, False, False, False

    try:
        import gi

        gi.require_version("Gst", "1.0")
        from gi.repository import Gst

        Gst.init(None)
        factory = Gst.ElementFactory.find("rtspsrc")
        if factory is None:
            return True, False, False, False, False, False

        element = factory.create(None)
        if element is None:
            return True, True, False, False, False, False

        properties = {
            spec.name
            for spec in element.list_properties()
        }

        return (
            True,
            True,
            "user-id" in properties,
            "user-pw" in properties,
            "protocols" in properties,
            "latency" in properties,
        )
    except Exception:
        return False, False, False, False, False, False


def current_gstreamer_backend_status() -> GStreamerBackendStatus:
    gst_inspect = shutil.which("gst-inspect-1.0")
    gst_launch = shutil.which("gst-launch-1.0")
    python_gi_present = importlib.util.find_spec("gi") is not None
    (
        python_importable,
        python_rtspsrc,
        user_id_property,
        user_pw_property,
        protocols_property,
        latency_property,
    ) = _python_gst_capabilities()
    cli_rtspsrc = _gst_element_available(gst_inspect, "rtspsrc")
    rtspsrc_available = python_rtspsrc or cli_rtspsrc

    safe_in_memory = all([
        python_importable,
        python_rtspsrc,
        user_id_property,
        user_pw_property,
        protocols_property,
        latency_property,
    ])

    return GStreamerBackendStatus(
        gst_inspect_path=gst_inspect,
        gst_launch_path=gst_launch,
        version=_gstreamer_version(gst_inspect),
        python_gi_present=python_gi_present,
        python_gst_importable=python_importable,
        rtspsrc_available=rtspsrc_available,
        user_id_property_available=user_id_property,
        user_pw_property_available=user_pw_property,
        protocols_property_available=protocols_property,
        latency_property_available=latency_property,
        safe_in_memory_credentials_supported=safe_in_memory,
        cli_backend_detected=bool(gst_launch and cli_rtspsrc),
    )


def _required_elements(codecs: list[str]) -> list[str]:
    required: set[str] = {"rtspsrc"}
    for codec in codecs:
        required.update(_CODEC_ELEMENTS.get(codec.upper(), ()))
    return sorted(required)


def _profile_readiness(
    metadata: RTSPSDPMetadata,
    backend: GStreamerBackendStatus,
) -> list[StreamProfileReadiness]:
    results: list[StreamProfileReadiness] = []

    for profile in metadata.profiles:
        codecs = sorted({
            track.codec.upper()
            for track in profile.tracks
            if track.codec
        })
        required = _required_elements(codecs)

        missing = [
            element
            for element in required
            if not _gst_element_available(
                backend.gst_inspect_path,
                element,
            )
        ]

        unsupported_codec = any(
            codec not in _CODEC_ELEMENTS
            for codec in codecs
        )

        results.append(
            StreamProfileReadiness(
                profile_token=profile.profile_token,
                profile_name=profile.profile_name,
                codecs=codecs,
                required_elements=required,
                missing_elements=missing,
                supported=(
                    profile.status == "available"
                    and bool(codecs)
                    and not unsupported_codec
                    and not missing
                    and backend.safe_in_memory_credentials_supported
                ),
            )
        )

    return results


async def camera_stream_readiness(
    device: DeviceRecord,
    *,
    timeout: float = 3.0,
) -> CameraStreamReadiness:
    if timeout < 0.5 or timeout > 10.0:
        raise ValueError("timeout must be between 0.5 and 10.0 seconds")

    backend = current_gstreamer_backend_status()

    if not backend.rtspsrc_available:
        return CameraStreamReadiness(
            device_id=device.id,
            name=device.display_name,
            status="backend_unavailable",
            backend=backend,
        )

    if not backend.safe_in_memory_credentials_supported:
        return CameraStreamReadiness(
            device_id=device.id,
            name=device.display_name,
            status="unsafe_cli_only",
            backend=backend,
        )

    metadata = await discover_rtsp_sdp_metadata(
        device,
        timeout=timeout,
    )

    if metadata.status != "available":
        return CameraStreamReadiness(
            device_id=device.id,
            name=device.display_name,
            status="metadata_unavailable",
            backend=backend,
            metadata_status=metadata.status,
        )

    profiles = _profile_readiness(metadata, backend)

    if profiles and all(item.supported for item in profiles):
        status: StreamReadinessStatus = "ready"
    else:
        status = "unsupported_codec"

    return CameraStreamReadiness(
        device_id=device.id,
        name=device.display_name,
        status=status,
        backend=backend,
        profiles=profiles,
        metadata_status=metadata.status,
    )
