from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .identity_links import find_identity_candidates
from .models import DeviceRecord


_CAMERA_DEVICE_TYPES = frozenset({
    "camera",
    "network_camera",
    "video_doorbell",
})

_CAMERA_SERVICE_PROTOCOLS = (
    ("_rtsp._tcp", "rtsp"),
    ("_onvif._tcp", "onvif"),
    ("_axis-video._tcp", "axis"),
)

_CAMERA_TEXT_MARKERS = (
    "camera",
    "doorbell",
    "blink",
    "reolink",
    "amcrest",
    "hikvision",
    "dahua",
    "arlo",
    "wyze cam",
)


class CameraServiceHint(BaseModel):
    protocol: str
    service_type: str
    host: str | None = None
    port: int | None = None


class CameraInventoryItem(BaseModel):
    device_id: str
    name: str
    vendor: str | None = None
    model: str | None = None
    device_type: str | None = None
    area: str | None = None
    category: str
    category_confidence: float
    identity_confidence: float
    ip_addresses: list[str] = Field(default_factory=list)
    mac_addresses: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    protocol_hints: list[str] = Field(default_factory=list)
    service_hints: list[CameraServiceHint] = Field(default_factory=list)
    live_feed_candidate: bool
    live_feed_verified: bool = False
    stream_access_implemented: bool = False
    control_supported: bool = False


class CameraInventory(BaseModel):
    count: int
    live_feed_candidate_count: int
    identity_candidate_count: int
    cameras: list[CameraInventoryItem] = Field(default_factory=list)
    possible_identity_links: list[dict[str, Any]] = Field(default_factory=list)
    identity_normalized: bool = True
    read_only: bool = True
    live_feed_access_implemented: bool = False
    control_supported: bool = False
    device_mutation_performed: bool = False


def _camera_text(device: DeviceRecord) -> str:
    parts = [
        device.display_name,
        device.vendor or "",
        device.model or "",
        device.device_type or "",
        *device.names,
    ]
    return " ".join(parts).lower()


def is_camera_device(device: DeviceRecord) -> bool:
    device_type = (device.device_type or "").lower()
    if device_type in _CAMERA_DEVICE_TYPES:
        return True

    if any(capability.lower().startswith("camera.") for capability in device.capabilities):
        return True

    for service in device.services:
        service_type = service.service_type.lower()
        if any(marker in service_type for marker, _ in _CAMERA_SERVICE_PROTOCOLS):
            return True

    text = _camera_text(device)
    return (
        device.category == "security"
        and any(marker in text for marker in _CAMERA_TEXT_MARKERS)
    )


def _service_hints(device: DeviceRecord) -> list[CameraServiceHint]:
    hints: dict[tuple[str, str, str | None, int | None], CameraServiceHint] = {}
    for service in device.services:
        service_type = service.service_type.lower()
        for marker, protocol in _CAMERA_SERVICE_PROTOCOLS:
            if marker not in service_type:
                continue
            hint = CameraServiceHint(
                protocol=protocol,
                service_type=service.service_type,
                host=service.host,
                port=service.port,
            )
            key = (protocol, service.service_type, service.host, service.port)
            hints[key] = hint
    return sorted(
        hints.values(),
        key=lambda item: (
            item.protocol,
            item.host or "",
            item.port or 0,
            item.service_type,
        ),
    )


def _protocol_hints(
    device: DeviceRecord,
    service_hints: list[CameraServiceHint],
) -> list[str]:
    protocols = {item.protocol for item in service_hints}
    capabilities = {item.lower() for item in device.capabilities}
    if "camera.stream.rtsp" in capabilities:
        protocols.add("rtsp")
    if "camera.onvif" in capabilities:
        protocols.add("onvif")
    if "camera.axis" in capabilities:
        protocols.add("axis")
    if "camera.upnp" in capabilities:
        protocols.add("upnp")
    return sorted(protocols)


def build_camera_inventory(devices: list[DeviceRecord]) -> CameraInventory:
    camera_devices = [device for device in devices if is_camera_device(device)]
    camera_devices.sort(key=lambda item: item.display_name.lower())

    cameras: list[CameraInventoryItem] = []
    for device in camera_devices:
        service_hints = _service_hints(device)
        protocols = _protocol_hints(device, service_hints)
        live_feed_candidate = bool(
            {"rtsp", "onvif", "axis"} & set(protocols)
            or "camera.video" in {item.lower() for item in device.capabilities}
        )
        cameras.append(
            CameraInventoryItem(
                device_id=device.id,
                name=device.display_name,
                vendor=device.vendor,
                model=device.model,
                device_type=device.device_type,
                area=device.area,
                category=device.category,
                category_confidence=device.category_confidence,
                identity_confidence=device.confidence,
                ip_addresses=sorted(device.ip_addresses),
                mac_addresses=sorted(device.mac_addresses),
                sources=sorted(source.value for source in device.sources),
                capabilities=sorted(device.capabilities),
                protocol_hints=protocols,
                service_hints=service_hints,
                live_feed_candidate=live_feed_candidate,
            )
        )

    candidates = find_identity_candidates(
        camera_devices,
        min_confidence=0.65,
        limit=500,
    )
    return CameraInventory(
        count=len(cameras),
        live_feed_candidate_count=sum(item.live_feed_candidate for item in cameras),
        identity_candidate_count=len(candidates),
        cameras=cameras,
        possible_identity_links=[
            candidate.model_dump(mode="json")
            for candidate in candidates
        ],
    )
