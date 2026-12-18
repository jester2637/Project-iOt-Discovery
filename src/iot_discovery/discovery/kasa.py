from __future__ import annotations

import math
import os
from typing import Any

from kasa import Discover

from ..models import DiscoverySource, Observation


KNOWN_SWITCH_MODELS = {
    "HS200",
    "HS220",
    "KS200",
    "KS200M",
    "KS220",
    "KS230",
    "KS240",
}
DIMMER_MODELS = {"HS220", "KS220", "KS230", "KS240"}


def _connection_metadata(device: object) -> dict[str, Any]:
    config = getattr(device, "config", None)
    to_dict = getattr(config, "to_dict", None)
    if not callable(to_dict):
        return {}
    data = to_dict()
    connection = data.get("connection_type", {}) if isinstance(data, dict) else {}
    return dict(connection) if isinstance(connection, dict) else {}


async def scan(timeout: float = 3.0) -> list[Observation]:
    target = os.environ.get("IOT_DISCOVERY_KASA_TARGET", "255.255.255.255")
    timeout_seconds = max(1, int(math.ceil(timeout)))
    found = await Discover.discover(
        target=target,
        discovery_timeout=timeout_seconds,
        timeout=timeout_seconds,
    )

    try:
        observations: list[Observation] = []
        for ip, device in found.items():
            model = str(getattr(device, "model", "") or "").strip() or None
            mac = str(getattr(device, "mac", "") or "").strip().lower()
            alias = str(getattr(device, "alias", "") or "").strip()
            connection = _connection_metadata(device)
            capabilities = {"kasa.local"}
            device_type: str | None = None

            if model in KNOWN_SWITCH_MODELS:
                device_type = "smart_switch"
                capabilities.add("power.switch")
            if model in DIMMER_MODELS:
                capabilities.add("kasa.dimmer")

            metadata: dict[str, Any] = {
                "library": "python-kasa",
                "device_class": type(device).__name__,
                "connection_type": connection,
            }
            if model in DIMMER_MODELS:
                metadata["dimmer"] = True

            observations.append(
                Observation(
                    source=DiscoverySource.KASA,
                    names={alias} if alias else set(),
                    ip_addresses={str(ip)},
                    mac_addresses={mac} if mac else set(),
                    vendor="TP-Link Corporation Limited",
                    model=model,
                    device_type=device_type,
                    capabilities=capabilities,
                    metadata=metadata,
                )
            )
        return observations
    finally:
        for device in found.values():
            try:
                await device.protocol.close()
            except Exception:
                pass
