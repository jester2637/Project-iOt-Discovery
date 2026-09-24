from __future__ import annotations

from enum import StrEnum
from urllib.parse import urljoin
import xml.etree.ElementTree as ET

import httpx
from pydantic import BaseModel, Field

from .capabilities import build_capability_contract
from .models import DeviceRecord


class ProbeStatus(StrEnum):
    VERIFIED = "verified"
    NOT_IMPLEMENTED = "not_implemented"
    UNAVAILABLE = "unavailable"
    ERROR = "error"


class AdapterProbeResult(BaseModel):
    adapter_id: str
    status: ProbeStatus
    read_only: bool = True
    endpoint: str | None = None
    evidence: list[str] = Field(default_factory=list)
    details: dict[str, object] = Field(default_factory=dict)
    error: str | None = None


def parse_upnp_description(xml_text: str, base_url: str) -> dict[str, object]:
    root = ET.fromstring(xml_text)

    def find_text(name: str) -> str | None:
        node = root.find(f".//{{*}}{name}")
        return node.text.strip() if node is not None and node.text else None

    services: list[dict[str, str | None]] = []
    for service in root.findall(".//{*}service"):
        def child_text(name: str) -> str | None:
            node = service.find(f"{{*}}{name}")
            return node.text.strip() if node is not None and node.text else None

        service_type = child_text("serviceType")
        control_url = child_text("controlURL")
        scpd_url = child_text("SCPDURL")
        services.append({
            "service_type": service_type,
            "control_url": urljoin(base_url, control_url) if control_url else None,
            "scpd_url": urljoin(base_url, scpd_url) if scpd_url else None,
        })

    return {
        "friendly_name": find_text("friendlyName"),
        "manufacturer": find_text("manufacturer"),
        "model_name": find_text("modelName"),
        "device_type": find_text("deviceType"),
        "services": services,
    }


def _upnp_locations(device: DeviceRecord) -> list[str]:
    ssdp = device.metadata.get("ssdp", {})
    service_locations = ssdp.get("service_locations", {})
    ordered: list[str] = []
    if isinstance(service_locations, dict):
        priority = ("RenderingControl", "AVTransport", "MediaRenderer")
        for token in priority:
            for service_type, location in service_locations.items():
                if token in str(service_type) and location:
                    ordered.append(str(location))
        ordered.extend(str(value) for value in service_locations.values() if value)
    locations = ssdp.get("locations", [])
    if isinstance(locations, list):
        ordered.extend(str(value) for value in locations if value)
    current = ssdp.get("location")
    if current:
        ordered.append(str(current))
    return list(dict.fromkeys(ordered))


async def probe_upnp_av(device: DeviceRecord, timeout: float = 3.0) -> AdapterProbeResult:
    locations = _upnp_locations(device)
    if not locations:
        return AdapterProbeResult(
            adapter_id="upnp-av",
            status=ProbeStatus.UNAVAILABLE,
            evidence=["missing:ssdp.location"],
        )

    attempts: list[dict[str, object]] = []
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        for location in locations:
            try:
                response = await client.get(location)
                response.raise_for_status()
                details = parse_upnp_description(response.text, location)
                service_types = {
                    str(item.get("service_type") or "")
                    for item in details.get("services", [])
                }
                verified = any(
                    token in service
                    for service in service_types
                    for token in ("RenderingControl", "AVTransport")
                )
                attempts.append({"endpoint": location, "service_types": sorted(service_types)})
                if verified:
                    details["probe_attempts"] = attempts
                    return AdapterProbeResult(
                        adapter_id="upnp-av",
                        status=ProbeStatus.VERIFIED,
                        endpoint=location,
                        evidence=["http_get:device_description", "xml:service_list"],
                        details=details,
                    )
            except Exception as exc:
                attempts.append({"endpoint": location, "error": f"{type(exc).__name__}: {exc}"})

    return AdapterProbeResult(
        adapter_id="upnp-av",
        status=ProbeStatus.UNAVAILABLE,
        evidence=["no_avtransport_or_renderingcontrol"],
        details={"probe_attempts": attempts},
    )


async def probe_device_adapters(device: DeviceRecord, timeout: float = 3.0) -> list[AdapterProbeResult]:
    contract = build_capability_contract(device)
    results: list[AdapterProbeResult] = []
    for adapter in contract.adapters:
        if adapter.id == "upnp-av":
            results.append(await probe_upnp_av(device, timeout=timeout))
            continue
        results.append(
            AdapterProbeResult(
                adapter_id=adapter.id,
                status=ProbeStatus.NOT_IMPLEMENTED,
                evidence=list(adapter.evidence),
            )
        )
    return results
