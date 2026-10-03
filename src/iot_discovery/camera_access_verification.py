from __future__ import annotations

import asyncio
import ipaddress
from typing import Literal

from pydantic import BaseModel, Field

from .camera_access import build_camera_access_inventory
from .models import DeviceRecord


VerificationStatus = Literal["reachable", "unreachable", "skipped"]


class CameraEndpointVerification(BaseModel):
    protocol: str
    access_kind: str
    role: str
    status: VerificationStatus
    ip_address: str | None = None
    port: int | None = None
    evidence: list[str] = Field(default_factory=list)
    error_type: str | None = None
    tcp_connection_attempted: bool = False
    credentials_used: bool = False
    protocol_request_sent: bool = False
    stream_fetch_performed: bool = False
    device_mutation_performed: bool = False


class CameraAccessVerification(BaseModel):
    device_id: str
    name: str
    attempted_endpoints: int
    reachable_endpoints: int
    results: list[CameraEndpointVerification] = Field(default_factory=list)
    read_only: bool = True
    registry_bound_targets_only: bool = True
    advertised_ports_only: bool = True
    credentials_used: bool = False
    protocol_request_sent: bool = False
    stream_fetch_performed: bool = False
    control_supported: bool = False
    device_mutation_performed: bool = False


_PROTOCOL_MARKERS = {
    "rtsp": ("_rtsp._tcp",),
    "onvif": ("_onvif._tcp",),
    "axis": ("_axis-video._tcp",),
}


def _local_ip_addresses(device: DeviceRecord) -> list[str]:
    addresses: list[str] = []
    for value in sorted(device.ip_addresses):
        try:
            address = ipaddress.ip_address(value)
        except ValueError:
            continue
        if address.is_multicast or address.is_unspecified:
            continue
        if not (address.is_private or address.is_link_local or address.is_loopback):
            continue
        addresses.append(str(address))
    return addresses


def _advertised_ports(device: DeviceRecord, protocol: str) -> list[int]:
    markers = _PROTOCOL_MARKERS.get(protocol, ())
    ports: set[int] = set()
    for service in device.services:
        service_type = service.service_type.lower()
        if not any(marker in service_type for marker in markers):
            continue
        port = service.port
        if port is None:
            continue
        if 1 <= int(port) <= 65535:
            ports.add(int(port))
    return sorted(ports)


async def _tcp_reachable(ip_address: str, port: int, timeout: float) -> tuple[bool, str | None]:
    writer = None
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip_address, port),
            timeout=timeout,
        )
        return True, None
    except Exception as exc:
        return False, type(exc).__name__
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


async def verify_camera_access(
    device: DeviceRecord,
    *,
    timeout: float = 1.5,
) -> CameraAccessVerification:
    if timeout < 0.2 or timeout > 5.0:
        raise ValueError("timeout must be between 0.2 and 5.0 seconds")

    inventory = build_camera_access_inventory([device])
    if not inventory.cameras:
        raise ValueError("Device is not recognized as a camera.")

    camera = inventory.cameras[0]
    local_ips = _local_ip_addresses(device)
    results: list[CameraEndpointVerification] = []
    attempted = 0
    reachable = 0

    for path in camera.access_paths:
        if path.access_kind not in {"local_standard", "vendor_local"}:
            results.append(
                CameraEndpointVerification(
                    protocol=path.protocol,
                    access_kind=path.access_kind,
                    role=path.role,
                    status="skipped",
                    evidence=[
                        *path.evidence,
                        "verification_skipped:non_local_access_path",
                    ],
                )
            )
            continue

        ports = _advertised_ports(device, path.protocol)
        if not local_ips or not ports:
            reason = (
                "verification_skipped:no_registry_local_ip"
                if not local_ips
                else "verification_skipped:no_advertised_port"
            )
            results.append(
                CameraEndpointVerification(
                    protocol=path.protocol,
                    access_kind=path.access_kind,
                    role=path.role,
                    status="skipped",
                    evidence=[*path.evidence, reason],
                )
            )
            continue

        for ip_address in local_ips:
            for port in ports:
                attempted += 1
                is_reachable, error_type = await _tcp_reachable(
                    ip_address,
                    port,
                    timeout,
                )
                if is_reachable:
                    reachable += 1
                results.append(
                    CameraEndpointVerification(
                        protocol=path.protocol,
                        access_kind=path.access_kind,
                        role=path.role,
                        status="reachable" if is_reachable else "unreachable",
                        ip_address=ip_address,
                        port=port,
                        evidence=[
                            *path.evidence,
                            "target:registry_ip",
                            "port:advertised_service",
                            "transport:tcp_connect_only",
                        ],
                        error_type=error_type,
                        tcp_connection_attempted=True,
                    )
                )

    return CameraAccessVerification(
        device_id=device.id,
        name=camera.name,
        attempted_endpoints=attempted,
        reachable_endpoints=reachable,
        results=results,
    )
