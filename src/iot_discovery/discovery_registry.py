from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from importlib import import_module
from types import MappingProxyType

from .models import Observation


class DiscoverySourceNotImplemented(LookupError):
    pass


@dataclass(frozen=True)
class DiscoverySourceSpec:
    source_id: str
    module: str
    callable_name: str = "scan"
    uses_timeout: bool = True
    mutating: bool = False


_DISCOVERY_SOURCES: Mapping[str, DiscoverySourceSpec] = MappingProxyType({
    "ble": DiscoverySourceSpec("ble", "iot_discovery.discovery.ble"),
    "kasa": DiscoverySourceSpec("kasa", "iot_discovery.discovery.kasa"),
    "mdns": DiscoverySourceSpec("mdns", "iot_discovery.discovery.mdns"),
    "neighbor": DiscoverySourceSpec(
        "neighbor", "iot_discovery.discovery.neighbors", uses_timeout=False
    ),
    "ssdp": DiscoverySourceSpec("ssdp", "iot_discovery.discovery.ssdp"),
})


def discovery_source_names() -> tuple[str, ...]:
    return tuple(sorted(_DISCOVERY_SOURCES))


def discovery_source_catalog() -> list[dict[str, object]]:
    return [
        {
            "source_id": spec.source_id,
            "uses_timeout": spec.uses_timeout,
            "mutating": spec.mutating,
        }
        for spec in sorted(_DISCOVERY_SOURCES.values(), key=lambda item: item.source_id)
    ]


async def run_discovery_source(
    source_id: str,
    timeout: float,
) -> list[Observation]:
    spec = _DISCOVERY_SOURCES.get(source_id)
    if spec is None:
        raise DiscoverySourceNotImplemented(
            f"Discovery source is not implemented: {source_id}"
        )
    if spec.mutating:
        raise PermissionError(
            f"Discovery source is marked mutating and cannot run: {source_id}"
        )
    module = import_module(spec.module)
    scanner = getattr(module, spec.callable_name)
    if spec.uses_timeout:
        return await scanner(timeout)
    return await scanner()
