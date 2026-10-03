from __future__ import annotations

from dataclasses import dataclass
from collections import defaultdict

from .models import DeviceRecord


@dataclass(frozen=True)
class Classification:
    category: str
    confidence: float
    evidence: tuple[str, ...]


def classify_device(device: DeviceRecord) -> Classification:
    scores: dict[str, float] = defaultdict(float)
    evidence: dict[str, list[str]] = defaultdict(list)

    def add(category: str, score: float, reason: str) -> None:
        if score > scores[category]:
            scores[category] = score
        if reason not in evidence[category]:
            evidence[category].append(reason)

    device_type = (device.device_type or "").lower()
    type_rules = {
        "media_player": ("media", 0.96),
        "computer": ("computer", 0.96),
        "hub": ("hub", 0.96),
        "thread_border_router": ("hub", 0.98),
        "homekit_accessory": ("smart_home", 0.82),
        "matter_node": ("smart_home", 0.84),
        "network_camera": ("security", 0.99),
        "camera": ("security", 0.98),
        "video_doorbell": ("security", 0.99),
    }
    if device_type in type_rules:
        category, score = type_rules[device_type]
        add(category, score, f"device_type:{device_type}")

    for capability in device.capabilities:
        cap = capability.lower()
        if cap.startswith("media."):
            add("media", 0.96, f"capability:{cap}")
        elif cap == "smartthings":
            add("hub", 0.96, "capability:smartthings")
        elif cap == "thread.border_router":
            add("hub", 0.98, "capability:thread.border_router")
        elif cap == "matter":
            add("smart_home", 0.84, "capability:matter")
        elif cap == "homekit":
            add("smart_home", 0.82, "capability:homekit")
        elif cap == "windows.delivery_optimization":
            add("computer", 0.93, "capability:windows.delivery_optimization")
        elif cap.startswith("camera."):
            add("security", 0.99, f"capability:{cap}")

    service_text = " ".join(service.service_type.lower() for service in device.services)
    service_rules = [
        (("_ipp.", "_printer.", "_pdl-datastream."), "printer", 0.98),
        (("_googlecast.", "_airplay.", "_raop.", "mediarenderer", "dialreceiver"), "media", 0.95),
        (("_meshcop.", "_smartthings."), "hub", 0.98),
        (("_matter.", "_matterd."), "smart_home", 0.84),
        (("_hap.",), "smart_home", 0.78),
        (("_workstation._tcp",), "computer", 0.94),
        (("_rtsp._tcp", "_onvif._tcp", "_axis-video._tcp"), "security", 0.99),
    ]
    for needles, category, score in service_rules:
        for needle in needles:
            if needle in service_text:
                add(category, score, f"service:{needle.strip('.')}")
                break

    names = " ".join(sorted(device.names)).lower()
    model = (device.model or "").lower()
    vendor = (device.vendor or "").lower()
    text = f"{names} {model} {vendor}".strip()

    keyword_rules = [
        (("fire tv", "apple tv", "chromecast", "roku", " television", " tv"), "media", 0.94),
        (("homepod", "speaker", "soundbar"), "media", 0.90),
        (("macbook", " imac", " laptop", " desktop", " pc", "server"), "computer", 0.99),
        (("iphone", " ipad", "pixel phone", "galaxy phone"), "mobile", 0.90),
        (("printer", "laserjet", "officejet", "deskjet"), "printer", 0.96),
        (("playstation", " ps5", " xbox"), "gaming", 0.98),
        (("camera", "doorbell", "blink", "reolink", "amcrest", "hikvision", "dahua", "arlo", "wyze cam"), "security", 0.95),
        (("thermostat", "ceiling fan", " fan ", "hvac"), "climate", 0.93),
        (("h617c", "h6008", " light", "bulb", "lamp", " led"), "lighting", 0.94),
        (("refrigerator", " fridge", " washer", " dryer", " oven", "dishwasher", "microwave"), "appliance", 0.95),
        (("smartthings hub", "hubv", "border router"), "hub", 0.97),
        (("router", "gateway", "access point", "firewalla", "peplink"), "network", 0.95),
    ]
    padded = f" {text} "
    for needles, category, score in keyword_rules:
        for needle in needles:
            if needle in padded:
                add(category, score, f"text:{needle.strip()}")
                break

    if "firewalla" in vendor:
        add("network", 0.96, "vendor:Firewalla")
    if "peplink" in vendor:
        add("network", 0.96, "vendor:Peplink")
    if "ge appliances" in vendor:
        add("appliance", 0.72, "vendor:GE Appliances")
    if "netgear" in vendor:
        add("network", 0.85, "vendor:NETGEAR")
    if "sony interactive entertainment" in vendor:
        add("gaming", 0.90, "vendor:Sony Interactive Entertainment")
    if "resideo" in vendor and not scores:
        add("climate", 0.65, "vendor:Resideo")
    if any(name in vendor for name in ("blink", "ring", "arlo", "reolink", "amcrest", "hikvision", "dahua", "wyze", "axis")):
        add("security", 0.90, f"vendor:{device.vendor}")

    if not scores:
        return Classification("unknown", 0.0, ())

    category = max(scores, key=lambda item: (scores[item], item))
    reasons = tuple(evidence[category][:6])
    return Classification(category, scores[category], reasons)
