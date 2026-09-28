from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from importlib import import_module
import math
from types import MappingProxyType
from urllib.parse import urljoin
import xml.etree.ElementTree as ET

import httpx
from kasa import Discover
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


async def probe_kasa_local(device: DeviceRecord, timeout: float = 3.0) -> AdapterProbeResult:
    ipv4 = sorted(value for value in device.ip_addresses if ":" not in value)
    if not ipv4:
        return AdapterProbeResult(
            adapter_id="kasa-local",
            status=ProbeStatus.UNAVAILABLE,
            evidence=["missing:ipv4_address"],
        )

    expected_macs = {value.lower() for value in device.mac_addresses}
    timeout_seconds = max(1, int(math.ceil(timeout)))
    attempts: list[dict[str, object]] = []

    for ip in ipv4:
        kasa_device = None
        try:
            kasa_device = await Discover.discover_single(
                ip, discovery_timeout=timeout_seconds, timeout=timeout_seconds
            )
            if kasa_device is None:
                attempts.append({"endpoint": ip, "error": "no discovery response"})
                continue

            found_mac = str(getattr(kasa_device, "mac", "") or "").lower()
            if expected_macs and found_mac not in expected_macs:
                attempts.append({
                    "endpoint": ip,
                    "error": "discovery MAC missing or did not match registry identity",
                    "mac": found_mac or None,
                })
                continue

            config = getattr(kasa_device, "config", None)
            to_dict = getattr(config, "to_dict", None)
            config_data = to_dict() if callable(to_dict) else {}
            connection = config_data.get("connection_type", {}) if isinstance(config_data, dict) else {}
            details = {
                "model": getattr(kasa_device, "model", None),
                "mac": found_mac or None,
                "device_class": type(kasa_device).__name__,
                "device_type": str(getattr(kasa_device, "device_type", "") or ""),
                "connection_type": connection,
                "state_query_attempted": False,
            }
            evidence = ["kasa:local_discovery_response"]
            if found_mac and found_mac in expected_macs:
                evidence.append("identity:mac_match")
            return AdapterProbeResult(
                adapter_id="kasa-local",
                status=ProbeStatus.VERIFIED,
                endpoint=ip,
                evidence=evidence,
                details=details,
            )
        except Exception as exc:
            attempts.append({"endpoint": ip, "error": f"{type(exc).__name__}: {exc}"})
        finally:
            if kasa_device is not None:
                try:
                    await kasa_device.protocol.close()
                except Exception:
                    pass

    return AdapterProbeResult(
        adapter_id="kasa-local",
        status=ProbeStatus.UNAVAILABLE,
        evidence=["no_kasa_discovery_response"],
        details={"probe_attempts": attempts},
    )


_PROBE_TARGETS: Mapping[str, tuple[str, str]] = MappingProxyType({
    "kasa-local": ("iot_discovery.adapter_probes", "probe_kasa_local"),
    "lg-webos-ssap": ("iot_discovery.tv_native_runtime", "probe_lg_webos"),
    "samsung-tv-websocket": ("iot_discovery.tv_native_runtime", "probe_samsung_tv"),
    "upnp-av": ("iot_discovery.adapter_probes", "probe_upnp_av"),
})


def adapter_probe_catalog() -> list[dict[str, object]]:
    return [
        {
            "adapter_id": adapter_id,
            "implemented": True,
            "read_only": True,
        }
        for adapter_id in sorted(_PROBE_TARGETS)
    ]


def has_adapter_probe(adapter_id: str | None) -> bool:
    return bool(adapter_id and adapter_id in _PROBE_TARGETS)


async def probe_adapter(
    device: DeviceRecord, adapter_id: str, *, timeout: float = 3.0,
    evidence: list[str] | None = None,
) -> AdapterProbeResult:
    target = _PROBE_TARGETS.get(adapter_id)
    if target is None:
        return AdapterProbeResult(
            adapter_id=adapter_id,
            status=ProbeStatus.NOT_IMPLEMENTED,
            evidence=list(evidence or []),
        )
    module_name, callable_name = target
    probe = getattr(import_module(module_name), callable_name)
    return await probe(device, timeout=timeout)


async def probe_device_adapters(device: DeviceRecord, timeout: float = 3.0) -> list[AdapterProbeResult]:
    contract = build_capability_contract(device)
    return [
        await probe_adapter(
            device, adapter.id, timeout=timeout, evidence=list(adapter.evidence)
        )
        for adapter in contract.adapters
    ]
