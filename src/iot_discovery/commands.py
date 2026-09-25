from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from .control_policy import current_control_policy
from .control_execution import control_executor_enabled, has_control_executor
from .command_planners import build_transport_plan, match_command_planner
from .models import DeviceRecord


class CommandOperation(StrEnum):
    MEDIA_SET_VOLUME = "media.set_volume"
    MEDIA_PLAY = "media.play"
    MEDIA_PAUSE = "media.pause"
    MEDIA_STOP = "media.stop"
    POWER_SET = "power.set"
    LIGHT_SET_BRIGHTNESS = "light.set_brightness"


class CommandPlan(BaseModel):
    device_id: str
    device_name: str
    operation: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    adapter_id: str | None = None
    protocol: str | None = None
    mutating: bool = True
    dry_run: bool = True
    policy_allowed: bool = False
    adapter_implemented: bool = False
    executor_enabled: bool = False
    authorization_required: bool = True
    executable: bool = False
    transport_details: dict[str, Any] = Field(default_factory=dict)
    reasons: list[str] = Field(default_factory=list)


def _normalize_parameters(operation: str, parameters: dict[str, Any]) -> dict[str, Any]:
    if operation == CommandOperation.MEDIA_SET_VOLUME:
        raw = parameters.get("volume", parameters.get("level"))
        if raw is None:
            raise ValueError("media.set_volume requires volume")
        if isinstance(raw, bool):
            raise ValueError("volume must be an integer from 0 to 100")
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError("volume must be an integer from 0 to 100") from exc
        if value < 0 or value > 100:
            raise ValueError("volume must be between 0 and 100")
        return {"volume": value}
    if operation in {
        CommandOperation.MEDIA_PLAY,
        CommandOperation.MEDIA_PAUSE,
        CommandOperation.MEDIA_STOP,
    }:
        return {}
    if operation == CommandOperation.POWER_SET:
        raw = parameters.get("on", parameters.get("state"))
        if not isinstance(raw, bool):
            raise ValueError("power.set requires boolean on")
        return {"on": raw}
    if operation == CommandOperation.LIGHT_SET_BRIGHTNESS:
        raw = parameters.get("brightness", parameters.get("level"))
        if raw is None or isinstance(raw, bool):
            raise ValueError("brightness must be an integer from 0 to 100")
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError("brightness must be an integer from 0 to 100") from exc
        if value < 0 or value > 100:
            raise ValueError("brightness must be between 0 and 100")
        return {"brightness": value}
    raise ValueError(f"Unsupported command operation: {operation}")



def plan_device_command(
    device: DeviceRecord,
    operation: str,
    parameters: dict[str, Any] | None = None,
) -> CommandPlan:
    normalized = _normalize_parameters(operation, parameters or {})
    policy = current_control_policy()
    adapter_id: str | None = None
    protocol: str | None = None
    transport_details: dict[str, Any] = {}
    reasons: list[str] = []

    planner = match_command_planner(device, operation)
    if planner is not None:
        adapter_id = planner.adapter_id
        protocol = planner.protocol
        transport_details = build_transport_plan(planner, operation, normalized)
    else:
        reasons.append("No matched adapter supports this operation for the device.")

    policy_allowed = bool(
        adapter_id
        and policy.enabled
        and adapter_id in policy.allowed_adapters
        and operation in policy.allowed_operations
        and device.id in policy.allowed_devices
    )
    if not policy.enabled:
        reasons.append(policy.reason)
    elif adapter_id:
        if adapter_id not in policy.allowed_adapters:
            reasons.append(f"Adapter is not explicitly enabled for writes: {adapter_id}")
        if operation not in policy.allowed_operations:
            reasons.append(f"Operation is not explicitly enabled for writes: {operation}")
        if device.id not in policy.allowed_devices:
            reasons.append(f"Device is not explicitly enabled for writes: {device.id}")

    adapter_implemented = has_control_executor(adapter_id)
    executor_enabled = control_executor_enabled(adapter_id)
    if adapter_id and not adapter_implemented:
        reasons.append(f"Write executor is not implemented for adapter: {adapter_id}")
    elif adapter_implemented and not executor_enabled:
        reasons.append(f"Write executor is disabled by provider gate: {adapter_id}")
    if adapter_implemented and executor_enabled:
        reasons.append("Scoped control grant authorization is required for execution.")

    return CommandPlan(
        device_id=device.id,
        device_name=device.display_name,
        operation=operation,
        parameters=normalized,
        adapter_id=adapter_id,
        protocol=protocol,
        policy_allowed=policy_allowed,
        adapter_implemented=adapter_implemented,
        executor_enabled=executor_enabled,
        authorization_required=True,
        executable=False,
        transport_details=transport_details,
        reasons=reasons,
    )
