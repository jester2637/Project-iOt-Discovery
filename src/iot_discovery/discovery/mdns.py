from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from zeroconf import ServiceBrowser, ServiceListener, Zeroconf, ZeroconfServiceTypes

from ..models import DiscoverySource, Observation, ServiceObservation

MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}$")


class _Collector(ServiceListener):
    def __init__(self) -> None:
        self.items: set[tuple[str, str]] = set()

    def add_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        self.items.add((type_, name))

    def update_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        self.items.add((type_, name))

    def remove_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        return None


def _decode_properties(properties: dict[bytes, bytes | None]) -> dict[str, str]:
    decoded: dict[str, str] = {}
    for key, value in properties.items():
        text_key = key.decode("utf-8", errors="replace")
        decoded[text_key] = "" if value is None else value.decode("utf-8", errors="replace")
    return decoded


def _instance_name(type_: str, name: str) -> str:
    if name.endswith(type_):
        return name[: -len(type_)].rstrip(".")
    return name.rstrip(".")


def _first(properties: dict[str, str], *keys: str) -> str | None:
    lowered = {key.lower(): value for key, value in properties.items()}
    for key in keys:
        value = lowered.get(key.lower())
        if value:
            return value.strip()
    return None


def _fingerprint(service_type: str, properties: dict[str, str], instance_name: str | None = None) -> dict[str, Any]:
    service = service_type.lower()
    names: set[str] = set()
    capabilities: set[str] = set()
    service_ids: set[str] = set()
    mac_addresses: set[str] = set()
    vendor = _first(properties, "manufacturer", "company")
    model = _first(properties, "model", "mn")
    device_type: str | None = None

    if service in {"_airplay._tcp.local.", "_raop._tcp.local."}:
        device_type = "media_player"
        model = model or _first(properties, "am")
        capabilities.add("media.airplay")
        identity = _first(properties, "deviceid", "pi")
        if identity:
            service_ids.add(f"airplay:{identity.lower()}")
    elif service == "_googlecast._tcp.local.":
        device_type = "media_player"
        capabilities.add("media.cast")
        friendly = _first(properties, "fn")
        if friendly:
            names.add(friendly)
        identity = _first(properties, "id")
        if identity:
            service_ids.add(f"googlecast:{identity.lower()}")
    elif service == "_amzn-wplay._tcp.local.":
        device_type = "media_player"
        capabilities.add("media.amazon")
        vendor = vendor or "Amazon"
        friendly = _first(properties, "n")
        if friendly:
            names.add(friendly)
        identity = _first(properties, "u")
        if identity:
            service_ids.add(f"firetv:{identity.lower()}")
    elif service in {"_matter._tcp.local.", "_matterd._udp.local."}:
        device_type = "matter_node"
        capabilities.add("matter")
        friendly = _first(properties, "dn")
        if friendly:
            names.add(friendly)
    elif service == "_meshcop._udp.local.":
        device_type = "thread_border_router"
        vendor = vendor or _first(properties, "vn")
        capabilities.add("thread.border_router")
    elif service in {"_smartthings._tcp.local.", "_smartthings-hedge._tcp.local."}:
        device_type = "hub"
        capabilities.add("smartthings")
        identity = _first(properties, "id")
        if identity:
            service_ids.add(f"smartthings:{identity.lower()}")
    elif service == "_hap._tcp.local.":
        device_type = "homekit_accessory"
        model = model or _first(properties, "md")
        capabilities.add("homekit")
        identity = _first(properties, "id")
        if identity:
            service_ids.add(f"homekit:{identity.lower()}")
    elif service == "_dosvc._tcp.local.":
        device_type = "computer"
        capabilities.add("windows.delivery_optimization")
    elif service == "_display._tcp.local.":
        identity_mac = _first(properties, "mac")
        if identity_mac and MAC_RE.match(identity_mac):
            mac_addresses.add(identity_mac.lower())
    elif service == "_workstation._tcp.local.":
        match = re.search(r"\[([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})\]\s*$", instance_name or "")
        if match:
            identity_mac = match.group(1).lower()
            if identity_mac != "00:00:00:00:00:00":
                mac_addresses.add(identity_mac)
    elif service in {
        "_rtsp._tcp.local.",
        "_onvif._tcp.local.",
        "_axis-video._tcp.local.",
    }:
        device_type = "network_camera"
        capabilities.add("camera.video")
        if service == "_rtsp._tcp.local.":
            capabilities.add("camera.stream.rtsp")
        if service == "_onvif._tcp.local.":
            capabilities.add("camera.onvif")
        if service == "_axis-video._tcp.local.":
            capabilities.add("camera.axis")
        identity = _first(properties, "uuid", "serial", "serialnumber")
        if identity:
            service_ids.add(f"camera:{identity.lower()}")

    return {
        "names": names,
        "vendor": vendor,
        "model": model,
        "device_type": device_type,
        "capabilities": capabilities,
        "service_ids": service_ids,
        "mac_addresses": mac_addresses,
    }


def _scan_sync(timeout: float) -> list[Observation]:
    zc = Zeroconf()
    try:
        type_timeout = min(max(timeout / 2, 0.5), 2.0)
        service_types = ZeroconfServiceTypes.find(zc=zc, timeout=type_timeout)
        service_types = tuple(item for item in service_types if item.endswith(".local."))
        if not service_types:
            return []

        collector = _Collector()
        browser = ServiceBrowser(zc, list(service_types), listener=collector)
        time.sleep(timeout)
        browser.cancel()

        observations: list[Observation] = []
        for type_, name in sorted(collector.items)[:200]:
            info = zc.get_service_info(type_, name, timeout=500)
            if info is None:
                continue

            properties = _decode_properties(info.properties)
            instance_name = _instance_name(type_, name)
            fingerprint = _fingerprint(type_, properties, instance_name)
            names = {instance_name} | fingerprint["names"]
            if info.server:
                names.add(info.server.rstrip("."))

            observations.append(
                Observation(
                    source=DiscoverySource.MDNS,
                    names=names,
                    ip_addresses=set(info.parsed_addresses()),
                    mac_addresses=fingerprint["mac_addresses"],
                    service_ids=fingerprint["service_ids"],
                    vendor=fingerprint["vendor"],
                    model=fingerprint["model"],
                    device_type=fingerprint["device_type"],
                    capabilities=fingerprint["capabilities"],
                    services=[
                        ServiceObservation(
                            service_type=type_,
                            name=instance_name,
                            host=info.server.rstrip(".") if info.server else None,
                            port=info.port,
                            properties=properties,
                        )
                    ],
                    metadata={"service_type": type_, "server": info.server},
                )
            )
        return observations
    finally:
        zc.close()


async def scan(timeout: float = 3.0) -> list[Observation]:
    return await asyncio.to_thread(_scan_sync, timeout)
