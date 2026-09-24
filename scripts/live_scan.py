from __future__ import annotations

import asyncio
import json

from iot_discovery.discovery import ble, mdns, neighbors, ssdp
from iot_discovery.registry import DeviceRegistry


async def main() -> None:
    registry = DeviceRegistry()
    scans = {
        "neighbor": neighbors.scan(),
        "mdns": mdns.scan(3.0),
        "ssdp": ssdp.scan(3.0),
        "ble": ble.scan(5.0),
    }
    results = await asyncio.gather(*scans.values(), return_exceptions=True)
    counts: dict[str, int] = {}
    errors: dict[str, str] = {}

    for name, result in zip(scans, results, strict=True):
        if isinstance(result, Exception):
            counts[name] = 0
            errors[name] = f"{type(result).__name__}: {result}"
            continue
        counts[name] = len(result)
        await registry.ingest_many(result)

    devices = await registry.list_devices()
    print(json.dumps({
        "observations": sum(counts.values()),
        "by_source": counts,
        "errors": errors,
        "device_count": len(devices),
        "stats": await registry.stats(),
    }, indent=2))

    for device in devices:
        print(json.dumps({
            "name": device.display_name,
            "ips": sorted(device.ip_addresses),
            "macs": sorted(device.mac_addresses),
            "ble": sorted(device.ble_addresses),
            "sources": sorted(source.value for source in device.sources),
            "services": len(device.services),
            "confidence": device.confidence,
        }, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
