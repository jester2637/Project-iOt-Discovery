from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from importlib import import_module
from types import MappingProxyType
from typing import Any

from .models import DeviceRecord


class StateProviderNotImplemented(LookupError):
    pass


@dataclass(frozen=True)
class StateProviderSpec:
    provider_id: str
    title: str
    capability: str | None
    reader: tuple[str, str]
    normalizer: tuple[str, str]
    read_only: bool = True
    replace_source: bool = True
    fingerprints: tuple[str, ...] = ()


@dataclass(frozen=True)
class StateProviderRead:
    provider_id: str
    state: Any
    normalized_values: dict[str, Any]
    replace_source: bool = True


_STATE_PROVIDERS: Mapping[str, StateProviderSpec] = MappingProxyType({
    "kasa-local": StateProviderSpec(
        provider_id="kasa-local",
        title="Kasa local",
        capability="kasa.local",
        reader=("iot_discovery.kasa_runtime", "read_kasa_state"),
        normalizer=("iot_discovery.live_state", "kasa_state_values"),
    ),
    "upnp-av": StateProviderSpec(
        provider_id="upnp-av",
        title="UPnP AV",
        capability="media.upnp_renderer",
        reader=("iot_discovery.upnp_runtime", "read_upnp_av_state"),
        normalizer=("iot_discovery.live_state", "upnp_av_state_values"),
        replace_source=False,
    ),
    "samsung-tv-websocket": StateProviderSpec(
        provider_id="samsung-tv-websocket",
        title="Samsung Smart TV local info",
        capability="media.upnp_renderer",
        reader=("iot_discovery.tv_native_runtime", "read_samsung_tv_state"),
        normalizer=("iot_discovery.live_state", "samsung_tv_state_values"),
        replace_source=False,
        fingerprints=("samsung",),
    ),
    "lg-webos-ssap": StateProviderSpec(
        provider_id="lg-webos-ssap",
        title="LG webOS SSAP read-only state",
        capability="media.upnp_renderer",
        reader=("iot_discovery.lg_webos_runtime", "read_lg_webos_state"),
        normalizer=("iot_discovery.live_state", "lg_webos_state_values"),
        replace_source=False,
        fingerprints=("lg", "webos"),
    ),
})


def state_provider_catalog() -> list[dict[str, object]]:
    return [
        {
            "provider_id": spec.provider_id,
            "title": spec.title,
            "capability": spec.capability,
            "read_only": spec.read_only,
        }
        for spec in sorted(_STATE_PROVIDERS.values(), key=lambda item: item.provider_id)
    ]


def has_state_provider(provider_id: str | None) -> bool:
    return bool(provider_id and provider_id in _STATE_PROVIDERS)


def supports_state_provider(device: DeviceRecord, provider_id: str) -> bool:
    spec = _STATE_PROVIDERS.get(provider_id)
    if spec is None:
        return False
    if spec.capability and spec.capability not in device.capabilities:
        return False
    if spec.fingerprints:
        text = " ".join([
            device.display_name, device.vendor or "", device.model or "", device.device_type or ""
        ]).lower()
        if not any(token in text for token in spec.fingerprints):
            return False
    return True


def _resolve(target: tuple[str, str]):
    module_name, callable_name = target
    return getattr(import_module(module_name), callable_name)


async def read_state_provider(
    device: DeviceRecord,
    provider_id: str,
    *,
    timeout: float = 3.0,
) -> StateProviderRead:
    spec = _STATE_PROVIDERS.get(provider_id)
    if spec is None:
        raise StateProviderNotImplemented(
            f"State provider is not implemented: {provider_id}"
        )
    reader = _resolve(spec.reader)
    normalizer = _resolve(spec.normalizer)
    state = await reader(device, timeout=timeout)
    values = dict(normalizer(state))
    return StateProviderRead(
        provider_id=provider_id,
        state=state,
        normalized_values=values,
        replace_source=spec.replace_source,
    )
