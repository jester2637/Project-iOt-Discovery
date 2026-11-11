from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .camera_inventory import CameraInventoryItem, build_camera_inventory
from .models import DeviceRecord


AccessKind = Literal["local_standard", "vendor_local", "vendor_cloud", "discovery_only", "unknown"]
AccessRole = Literal["live_stream", "capability_discovery", "metadata", "unknown"]


class CameraAccessPath(BaseModel):
    access_kind: AccessKind
    protocol: str
    role: AccessRole
    provider: str | None = None
    evidence: list[str] = Field(default_factory=list)
    advertised: bool = False
    credentials_required: bool | None = None
    verified: bool = False
    probe_performed: bool = False
    stream_fetch_performed: bool = False


class CameraAccessCapability(BaseModel):
    device_id: str
    name: str
    vendor: str | None = None
    model: str | None = None
    area: str | None = None
    access_paths: list[CameraAccessPath] = Field(default_factory=list)
    local_standard_advertised: bool
    vendor_integration_candidate: bool
    live_feed_candidate: bool
    live_feed_verified: bool = False
    verification_performed: bool = False
    credentials_used: bool = False
    stream_fetch_performed: bool = False
    control_supported: bool = False


class CameraAccessInventory(BaseModel):
    count: int
    local_standard_candidate_count: int
    vendor_integration_candidate_count: int
    unknown_access_count: int
    cameras: list[CameraAccessCapability] = Field(default_factory=list)
    read_only: bool = True
    active_probe_implemented: bool = False
    protocol_verification_implemented: bool = False
    credential_broker_implemented: bool = False
    media_metadata_discovery_implemented: bool = False
    sdp_metadata_discovery_implemented: bool = False
    stream_backend_readiness_implemented: bool = False
    stream_engine_implemented: bool = False
    stream_execution_gate_implemented: bool = False
    bounded_stream_execution_implemented: bool = False
    camera_playback_surface_exposed: bool = False
    credentials_used: bool = False
    stream_fetch_implemented: bool = True
    control_supported: bool = False
    device_mutation_performed: bool = False


def _camera_text(camera: CameraInventoryItem) -> str:
    return " ".join(
        value
        for value in (
            camera.name,
            camera.vendor or "",
            camera.model or "",
        )
        if value
    ).lower()


def _local_paths(camera: CameraInventoryItem) -> list[CameraAccessPath]:
    paths: list[CameraAccessPath] = []
    protocols = set(camera.protocol_hints)

    if "rtsp" in protocols:
        paths.append(
            CameraAccessPath(
                access_kind="local_standard",
                protocol="rtsp",
                role="live_stream",
                evidence=["advertised_protocol:rtsp"],
                advertised=True,
                credentials_required=None,
            )
        )

    if "onvif" in protocols:
        paths.append(
            CameraAccessPath(
                access_kind="local_standard",
                protocol="onvif",
                role="capability_discovery",
                evidence=["advertised_protocol:onvif"],
                advertised=True,
                credentials_required=None,
            )
        )

    if "axis" in protocols:
        paths.append(
            CameraAccessPath(
                access_kind="vendor_local",
                protocol="axis",
                role="capability_discovery",
                provider="axis",
                evidence=["advertised_protocol:axis"],
                advertised=True,
                credentials_required=None,
            )
        )

    if "upnp" in protocols:
        paths.append(
            CameraAccessPath(
                access_kind="discovery_only",
                protocol="upnp",
                role="metadata",
                evidence=["advertised_protocol:upnp"],
                advertised=True,
                credentials_required=False,
            )
        )

    return paths


def _vendor_cloud_path(camera: CameraInventoryItem) -> CameraAccessPath | None:
    text = _camera_text(camera)
    capabilities = {
        value.lower()
        for value in camera.capabilities
    }

    if (
        "camera.provider.blink" in capabilities
        or "blink" in text
    ):
        return CameraAccessPath(
            access_kind="vendor_cloud",
            protocol="blink-cloud",
            role="live_stream",
            provider="blink",
            evidence=[
                "vendor_profile:blink",
                "live_view_path:vendor_app_or_alexa",
            ],
            advertised=False,
            credentials_required=True,
        )

    return None


def build_camera_access_inventory(
    devices: list[DeviceRecord],
) -> CameraAccessInventory:
    inventory = build_camera_inventory(devices)
    capabilities: list[CameraAccessCapability] = []

    for camera in inventory.cameras:
        paths = _local_paths(camera)
        vendor_path = _vendor_cloud_path(camera)
        if vendor_path is not None:
            paths.append(vendor_path)

        has_local = any(path.access_kind == "local_standard" for path in paths)
        has_vendor = any(
            path.access_kind in {"vendor_local", "vendor_cloud"}
            for path in paths
        )

        if not paths:
            paths.append(
                CameraAccessPath(
                    access_kind="unknown",
                    protocol="unknown",
                    role="unknown",
                    evidence=["camera_identity_without_access_protocol"],
                    advertised=False,
                    credentials_required=None,
                )
            )

        live_feed_candidate = any(
            path.role == "live_stream"
            for path in paths
        )

        capabilities.append(
            CameraAccessCapability(
                device_id=camera.device_id,
                name=camera.name,
                vendor=camera.vendor,
                model=camera.model,
                area=camera.area,
                access_paths=paths,
                local_standard_advertised=has_local,
                vendor_integration_candidate=has_vendor,
                live_feed_candidate=live_feed_candidate,
            )
        )

    return CameraAccessInventory(
        count=len(capabilities),
        local_standard_candidate_count=sum(
            item.local_standard_advertised
            for item in capabilities
        ),
        vendor_integration_candidate_count=sum(
            item.vendor_integration_candidate
            for item in capabilities
        ),
        unknown_access_count=sum(
            all(path.access_kind == "unknown" for path in item.access_paths)
            for item in capabilities
        ),
        cameras=capabilities,
        active_probe_implemented=True,
        protocol_verification_implemented=True,
        credential_broker_implemented=True,
        media_metadata_discovery_implemented=True,
        sdp_metadata_discovery_implemented=True,
        stream_backend_readiness_implemented=True,
        stream_engine_implemented=True,
        stream_execution_gate_implemented=True,
        bounded_stream_execution_implemented=True,
        camera_playback_surface_exposed=True,
    )
