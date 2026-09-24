from __future__ import annotations

import argparse
import asyncio
import json

from iot_discovery.persistence import SQLiteStore
from iot_discovery.registry import DeviceRegistry
from iot_discovery.upnp_runtime import read_upnp_av_state


async def main(device_id: str) -> None:
    registry = DeviceRegistry(store=SQLiteStore("data/iot_discovery.db"))
    devices = {item.id: item for item in await registry.list_devices()}
    device = devices.get(device_id)
    if device is None:
        raise SystemExit(f"unknown device: {device_id}")
    state = await read_upnp_av_state(device)
    print(json.dumps(state.model_dump(mode="json"), indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("device_id")
    args = parser.parse_args()
    asyncio.run(main(args.device_id))
