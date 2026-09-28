from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from .models import DeviceRecord


class CapabilityStatus(StrEnum):
    OBSERVED = "observed"
    PLANNED = "planned"
    AVAILABLE = "available"


class CapabilityDescriptor(BaseModel):
    id: str
    title: str
    domain: str
    status: CapabilityStatus
    operations: list[str] = Field(default_factory=list)
    adapter_id: str | None = None
    confidence: float = 0.0
    evidence: list[str] = Field(default_factory=list)


class AdapterDescriptor(BaseModel):
    id: str
    title: str
    protocol: str
    status: CapabilityStatus
    operations: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)


class DeviceCapabilityContract(BaseModel):
    device_id: str
    device_name: str
    writable: bool = False
    capabilities: list[CapabilityDescriptor] = Field(default_factory=list)
    adapters: list[AdapterDescriptor] = Field(default_factory=list)


_PROTOCOL_CAPABILITIES: dict[str, tuple[str, str, str]] = {
    "media.airplay": ("protocol.airplay", "AirPlay target", "media"),
    "media.cast": ("protocol.google_cast", "Google Cast target", "media"),
    "media.amazon": ("protocol.firetv", "Amazon Fire TV protocol", "media"),
    "media.dial": ("protocol.dial", "DIAL application target", "media"),
    "media.upnp_renderer": ("protocol.upnp_av", "UPnP AV renderer", "media"),
    "matter": ("protocol.matter", "Matter node", "smart_home"),
    "thread.border_router": ("network.thread_border_router", "Thread border router", "network"),
    "smartthings": ("protocol.smartthings", "SmartThings hub", "smart_home"),
    "homekit": ("protocol.homekit", "HomeKit accessory", "smart_home"),
    "windows.delivery_optimization": ("protocol.windows_do", "Windows peer", "computer"),
    "upnp": ("protocol.upnp", "UPnP device", "network"),
    "kasa.local": ("protocol.kasa", "Kasa local device", "smart_home"),
}


def _text(device: DeviceRecord) -> str:
    values = [device.display_name, device.vendor or "", device.model or "", device.device_type or ""]
    return " ".join(values).lower()


def _adapter(
    adapter_id: str,
    title: str,
    protocol: str,
    operations: list[str],
    evidence: list[str],
) -> AdapterDescriptor:
    return AdapterDescriptor(
        id=adapter_id,
        title=title,
        protocol=protocol,
        status=CapabilityStatus.PLANNED,
        operations=operations,
        evidence=evidence,
    )


def _potential_capability(
    cap_id: str,
    title: str,
    domain: str,
    adapter_id: str,
    operations: list[str],
    evidence: list[str],
    confidence: float,
) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        id=cap_id,
        title=title,
        domain=domain,
        status=CapabilityStatus.PLANNED,
        operations=operations,
        adapter_id=adapter_id,
        confidence=confidence,
        evidence=evidence,
    )


def build_capability_contract(device: DeviceRecord) -> DeviceCapabilityContract:
    capabilities: list[CapabilityDescriptor] = []
    adapters: list[AdapterDescriptor] = []
    seen_caps: set[str] = set()
    seen_adapters: set[str] = set()

    for raw in sorted(device.capabilities):
        mapped = _PROTOCOL_CAPABILITIES.get(raw)
        if not mapped:
            continue
        cap_id, title, domain = mapped
        if cap_id in seen_caps:
            continue
        seen_caps.add(cap_id)
        capabilities.append(
            CapabilityDescriptor(
                id=cap_id,
                title=title,
                domain=domain,
                status=CapabilityStatus.OBSERVED,
                confidence=0.95,
                evidence=[f"discovery:{raw}"],
            )
        )

    text = _text(device)
    raw_caps = {value.lower() for value in device.capabilities}
    def add_adapter(item: AdapterDescriptor) -> None:
        if item.id not in seen_adapters:
            adapters.append(item)
            seen_adapters.add(item.id)

    def add_potential(item: CapabilityDescriptor) -> None:
        if item.id not in seen_caps:
            capabilities.append(item)
            seen_caps.add(item.id)

    if "media.upnp_renderer" in raw_caps:
        evidence = ["discovery:media.upnp_renderer"]
        add_adapter(_adapter(
            "upnp-av", "UPnP AV", "upnp-av",
            ["media.play", "media.pause", "media.stop", "media.set_volume"], evidence,
        ))
        add_potential(_potential_capability(
            "media.playback", "Media playback", "media", "upnp-av",
            ["play", "pause", "stop"], evidence, 0.82,
        ))
        add_potential(_potential_capability(
            "media.volume", "Volume control", "media", "upnp-av",
            ["set_volume"], evidence, 0.72,
        ))

    if ("webos" in text or "lg" in text) and device.category == "media":
        evidence = ["fingerprint:lg_webos_media"]
        add_adapter(_adapter(
            "lg-webos-ssap", "LG webOS SSAP", "webos-ssap",
            ["state.read"], evidence,
        ))
        add_potential(_potential_capability(
            "media.native_state", "Native TV state", "media", "lg-webos-ssap",
            ["read"], evidence, 0.9,
        ))

    if "samsung" in text and device.category == "media":
        evidence = ["fingerprint:samsung_media"]
        add_adapter(_adapter(
            "samsung-tv-websocket", "Samsung Smart TV", "samsung-ws",
            ["media.key", "volume.set", "power.off", "power.wake"], evidence,
        ))
        add_potential(_potential_capability(
            "media.remote", "Remote control", "media", "samsung-tv-websocket",
            ["key"], evidence, 0.9,
        ))
        add_potential(_potential_capability(
            "device.power", "Power control", "power", "samsung-tv-websocket",
            ["off", "wake"], evidence, 0.78,
        ))

    if "vizio" in text and device.category == "media":
        evidence = ["fingerprint:vizio_media"]
        add_adapter(_adapter(
            "vizio-smartcast", "Vizio SmartCast", "vizio-smartcast",
            ["media.key", "volume.set", "power.set"], evidence,
        ))
        add_potential(_potential_capability(
            "media.remote", "Remote control", "media", "vizio-smartcast",
            ["key"], evidence, 0.9,
        ))
        add_potential(_potential_capability(
            "device.power", "Power control", "power", "vizio-smartcast",
            ["set"], evidence, 0.85,
        ))

    if "media.amazon" in raw_caps or "fire tv" in text:
        evidence = ["fingerprint:fire_tv"]
        add_adapter(_adapter(
            "firetv-adb", "Fire TV ADB", "adb",
            ["media.key", "app.launch", "power.sleep", "power.wake"], evidence,
        ))
        add_potential(_potential_capability(
            "media.remote", "Remote control", "media", "firetv-adb",
            ["key", "launch_app"], evidence, 0.86,
        ))
        add_potential(_potential_capability(
            "device.power", "Power control", "power", "firetv-adb",
            ["sleep", "wake"], evidence, 0.72,
        ))

    if device.category == "lighting" and any(token in text for token in ("govee", "h617c", "h6008", "ihoment")):
        evidence = ["fingerprint:govee_lighting"]
        add_adapter(_adapter(
            "govee-ble", "Govee BLE", "govee-ble",
            ["power.set", "brightness.set", "color.set"], evidence,
        ))
        for cap_id, title, operation in (
            ("device.power", "Power control", "set"),
            ("light.brightness", "Brightness", "set"),
            ("light.color", "Color", "set_rgb"),
        ):
            add_potential(_potential_capability(
                cap_id, title, "lighting", "govee-ble",
                [operation], evidence, 0.88,
            ))

    if "kasa.local" in raw_caps or device.device_type == "smart_switch":
        evidence = (
            ["discovery:kasa.local"]
            if "kasa.local" in raw_caps
            else ["user_confirmed:kasa_smart_switch"]
        )
        operations = ["power.get", "power.set"]
        if "kasa.dimmer" in raw_caps:
            operations.extend(["brightness.get", "brightness.set"])
        add_adapter(_adapter(
            "kasa-local", "Kasa local", "kasa", operations, evidence,
        ))
        add_potential(_potential_capability(
            "device.power", "Power control", "power", "kasa-local",
            ["get", "set"], evidence, 0.98,
        ))
        if "kasa.dimmer" in raw_caps:
            add_potential(_potential_capability(
                "light.brightness", "Brightness", "lighting", "kasa-local",
                ["get", "set"], ["discovery:kasa.dimmer"], 0.98,
            ))

    if "homekit" in raw_caps:
        evidence = ["discovery:homekit"]
        add_adapter(_adapter(
            "homekit-local", "HomeKit local", "hap",
            ["accessory.read", "accessory.write"], evidence,
        ))
    if "matter" in raw_caps:
        evidence = ["discovery:matter"]
        add_adapter(_adapter(
            "matter-local", "Matter local", "matter",
            ["attribute.read", "attribute.write", "command.invoke"], evidence,
        ))

    if "smartthings" in raw_caps:
        evidence = ["discovery:smartthings"]
        add_adapter(_adapter(
            "smartthings-local", "SmartThings hub", "smartthings",
            ["bridge.discover", "bridge.command"], evidence,
        ))

    return DeviceCapabilityContract(
        device_id=device.id,
        device_name=device.display_name,
        writable=any(item.status == CapabilityStatus.AVAILABLE for item in capabilities),
        capabilities=sorted(capabilities, key=lambda item: (item.domain, item.id)),
        adapters=sorted(adapters, key=lambda item: item.id),
    )


def adapter_catalog() -> list[dict[str, object]]:
    return [
        {"id": "upnp-av", "status": "planned", "scope": "UPnP AV renderers"},
        {"id": "lg-webos-ssap", "status": "planned", "scope": "LG webOS TVs"},
        {"id": "samsung-tv-websocket", "status": "planned", "scope": "Samsung Smart TVs"},
        {"id": "vizio-smartcast", "status": "planned", "scope": "Vizio SmartCast TVs"},
        {"id": "firetv-adb", "status": "planned", "scope": "Amazon Fire TV"},
        {"id": "govee-ble", "status": "planned", "scope": "Govee BLE lighting"},
        {"id": "homekit-local", "status": "planned", "scope": "HomeKit accessories"},
        {"id": "matter-local", "status": "planned", "scope": "Matter nodes"},
        {"id": "smartthings-local", "status": "planned", "scope": "SmartThings hubs"},
        {"id": "kasa-local", "status": "planned", "scope": "Kasa smart switches"},
    ]
