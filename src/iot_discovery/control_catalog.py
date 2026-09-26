from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .command_planners import device_command_operation_catalog
from .control_execution import control_executor_enabled, has_control_executor
from .control_sessions import safe_control_profile_catalog
from .models import DeviceRecord


class ControlParameterDescriptor(BaseModel):
    name: str
    value_type: str
    required: bool = True
    minimum: int | None = None
    maximum: int | None = None
    step: int | None = None


class DeviceControlCapability(BaseModel):
    operation: str
    label: str
    domain: str
    control_type: str
    state_key: str | None = None
    parameters: list[ControlParameterDescriptor] = Field(default_factory=list)
    adapter_id: str
    protocol: str
    required_capabilities: list[str] = Field(default_factory=list)
    dry_run_planning_available: bool = True
    executor_implemented: bool = False
    executor_enabled: bool = False
    reviewed_profile_ids: list[str] = Field(default_factory=list)
    reviewed_for_physical_execution: bool = False
    generic_execution_exposed: bool = False




class FleetControlDevice(BaseModel):
    device_id: str
    device_name: str
    domains: list[str] = Field(default_factory=list)
    operations: list[str] = Field(default_factory=list)
    reviewed_operations: list[str] = Field(default_factory=list)


class FleetControlInventory(BaseModel):
    total_devices: int = 0
    devices_with_logical_controls: int = 0
    devices_with_reviewed_control: int = 0
    logical_operation_count: int = 0
    reviewed_operation_count: int = 0
    domain_counts: dict[str, int] = Field(default_factory=dict)
    devices: list[FleetControlDevice] = Field(default_factory=list)


class DeviceControlCatalog(BaseModel):
    device_id: str
    device_name: str
    domains: list[str] = Field(default_factory=list)
    operations: list[DeviceControlCapability] = Field(default_factory=list)
    reviewed_profile_count: int = 0
    physical_execution_requires_reviewed_profile: bool = True
    generic_execution_exposed: bool = False


_OPERATION_METADATA: dict[str, dict[str, Any]] = {
    "power.set": {
        "label": "Power", "domain": "power", "control_type": "toggle",
        "state_key": "power.on",
        "parameters": [ControlParameterDescriptor(name="on", value_type="boolean")],
    },
    "light.set_brightness": {
        "label": "Brightness", "domain": "lighting", "control_type": "slider",
        "state_key": "light.brightness",
        "parameters": [ControlParameterDescriptor(
            name="brightness", value_type="integer", minimum=0, maximum=100, step=1
        )],
    },
    "media.set_volume": {
        "label": "Volume", "domain": "media", "control_type": "slider",
        "state_key": "media.volume",
        "parameters": [ControlParameterDescriptor(
            name="volume", value_type="integer", minimum=0, maximum=100, step=1
        )],
    },
    "media.play": {
        "label": "Play", "domain": "media", "control_type": "action",
        "state_key": "media.transport_state", "parameters": [],
    },
    "media.pause": {
        "label": "Pause", "domain": "media", "control_type": "action",
        "state_key": "media.transport_state", "parameters": [],
    },
    "media.stop": {
        "label": "Stop", "domain": "media", "control_type": "action",
        "state_key": "media.transport_state", "parameters": [],
    },
}


def _operation_metadata(operation: str) -> dict[str, Any]:
    metadata = _OPERATION_METADATA.get(operation)
    if metadata is not None:
        return metadata
    return {
        "label": operation, "domain": operation.split(".", 1)[0],
        "control_type": "action", "state_key": None, "parameters": [],
    }


def build_device_control_catalog(device: DeviceRecord) -> DeviceControlCatalog:
    reviewed_profiles = safe_control_profile_catalog()
    rows: list[DeviceControlCapability] = []
    for item in device_command_operation_catalog(device):
        profile_ids = sorted(
            str(profile["profile_id"])
            for profile in reviewed_profiles
            if profile.get("device_id") == device.id
            and profile.get("adapter_id") == item["adapter_id"]
            and profile.get("operation") == item["operation"]
        )
        adapter_id = str(item["adapter_id"])
        operation = str(item["operation"])
        metadata = _operation_metadata(operation)
        rows.append(DeviceControlCapability(
            operation=operation,
            label=str(metadata["label"]),
            domain=str(metadata["domain"]),
            control_type=str(metadata["control_type"]),
            state_key=metadata.get("state_key"),
            parameters=list(metadata.get("parameters") or []),
            adapter_id=adapter_id,
            protocol=str(item["protocol"]),
            required_capabilities=list(item["required_capabilities"]),
            dry_run_planning_available=True,
            executor_implemented=has_control_executor(adapter_id),
            executor_enabled=control_executor_enabled(adapter_id),
            reviewed_profile_ids=profile_ids,
            reviewed_for_physical_execution=bool(profile_ids),
            generic_execution_exposed=False,
        ))
    rows.sort(key=lambda value: (value.domain, value.label, value.adapter_id))
    reviewed_count = sum(1 for row in rows if row.reviewed_for_physical_execution)
    return DeviceControlCatalog(
        device_id=device.id,
        device_name=device.display_name,
        domains=sorted({row.domain for row in rows}),
        operations=rows,
        reviewed_profile_count=reviewed_count,
    )


def build_fleet_control_inventory(devices: list[DeviceRecord]) -> FleetControlInventory:
    rows: list[FleetControlDevice] = []
    domain_counts: dict[str, int] = {}
    logical_operation_count = 0
    reviewed_operation_count = 0
    for device in devices:
        catalog = build_device_control_catalog(device)
        if not catalog.operations:
            continue
        reviewed = sorted(
            item.operation for item in catalog.operations
            if item.reviewed_for_physical_execution
        )
        operations = sorted(item.operation for item in catalog.operations)
        logical_operation_count += len(operations)
        reviewed_operation_count += len(reviewed)
        for domain in catalog.domains:
            domain_counts[domain] = domain_counts.get(domain, 0) + 1
        rows.append(FleetControlDevice(
            device_id=device.id,
            device_name=device.display_name,
            domains=catalog.domains,
            operations=operations,
            reviewed_operations=reviewed,
        ))
    rows.sort(key=lambda item: (item.device_name.lower(), item.device_id))
    return FleetControlInventory(
        total_devices=len(devices),
        devices_with_logical_controls=len(rows),
        devices_with_reviewed_control=sum(bool(item.reviewed_operations) for item in rows),
        logical_operation_count=logical_operation_count,
        reviewed_operation_count=reviewed_operation_count,
        domain_counts=dict(sorted(domain_counts.items())),
        devices=rows,
    )
