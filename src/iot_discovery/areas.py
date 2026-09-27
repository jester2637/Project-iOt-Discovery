from __future__ import annotations

from collections import defaultdict

from pydantic import BaseModel, Field

from .control_catalog import build_device_control_catalog
from .models import DeviceRecord


class AreaDevice(BaseModel):
    device_id: str
    device_name: str
    category: str
    logical_control: bool = False
    reviewed_control: bool = False


class AreaSummary(BaseModel):
    name: str
    device_count: int = 0
    devices_with_logical_controls: int = 0
    devices_with_reviewed_control: int = 0
    devices: list[AreaDevice] = Field(default_factory=list)


class AreaInventory(BaseModel):
    area_count: int = 0
    assigned_devices: int = 0
    unassigned_devices: int = 0
    areas: list[AreaSummary] = Field(default_factory=list)


def build_area_inventory(devices: list[DeviceRecord]) -> AreaInventory:
    grouped: dict[str, list[AreaDevice]] = defaultdict(list)
    assigned = 0
    for device in devices:
        if not device.area:
            continue
        assigned += 1
        catalog = build_device_control_catalog(device)
        grouped[device.area].append(AreaDevice(
            device_id=device.id,
            device_name=device.display_name,
            category=device.category,
            logical_control=bool(catalog.operations),
            reviewed_control=bool(catalog.reviewed_profile_count),
        ))
    areas: list[AreaSummary] = []
    for name, rows in grouped.items():
        rows.sort(key=lambda item: (item.device_name.lower(), item.device_id))
        areas.append(AreaSummary(
            name=name,
            device_count=len(rows),
            devices_with_logical_controls=sum(item.logical_control for item in rows),
            devices_with_reviewed_control=sum(item.reviewed_control for item in rows),
            devices=rows,
        ))
    areas.sort(key=lambda item: item.name.lower())
    return AreaInventory(
        area_count=len(areas),
        assigned_devices=assigned,
        unassigned_devices=max(0, len(devices) - assigned),
        areas=areas,
    )
