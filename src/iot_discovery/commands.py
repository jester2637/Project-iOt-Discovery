from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from .control_policy import current_control_policy
from .control_execution import has_control_executor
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


def _upnp_plan(operation: str, parameters: dict[str, Any]) -> dict[str, Any]:
    if operation == CommandOperation.MEDIA_SET_VOLUME:
        return {
            "service_type": "urn:schemas-upnp-org:service:RenderingControl:1",
            "action": "SetVolume",
            "arguments": {
                "InstanceID": "0",
                "Channel": "Master",
                "DesiredVolume": str(parameters["volume"]),
            },
        }
    action = {
        CommandOperation.MEDIA_PLAY: "Play",
        CommandOperation.MEDIA_PAUSE: "Pause",
        CommandOperation.MEDIA_STOP: "Stop",
    }[CommandOperation(operation)]
    arguments = {"InstanceID": "0"}
    if operation == CommandOperation.MEDIA_PLAY:
        arguments["Speed"] = "1"
    return {
        "service_type": "urn:schemas-upnp-org:service:AVTransport:1",
        "action": action,
        "arguments": arguments,
    }


def _kasa_plan(operation: str, parameters: dict[str, Any]) -> dict[str, Any]:
    if operation == CommandOperation.POWER_SET:
        return {
            "method": "turn_on" if parameters["on"] else "turn_off",
            "arguments": {},
        }
    if operation == CommandOperation.LIGHT_SET_BRIGHTNESS:
        return {
            "method": "set_brightness",
            "arguments": {"brightness": parameters["brightness"]},
        }
    raise ValueError(f"Unsupported Kasa operation: {operation}")


def plan_device_command(
    device: DeviceRecord,
    operation: str,
    parameters: dict[str, Any] | None = None,
) -> CommandPlan:
    normalized = _normalize_parameters(operation, parameters or {})
    raw_caps = {value.lower() for value in device.capabilities}
    policy = current_control_policy()
    adapter_id: str | None = None
    protocol: str | None = None
    transport_details: dict[str, Any] = {}
    reasons: list[str] = []

    media_operations = {
        CommandOperation.MEDIA_SET_VOLUME,
        CommandOperation.MEDIA_PLAY,
        CommandOperation.MEDIA_PAUSE,
        CommandOperation.MEDIA_STOP,
    }
    if operation in media_operations and "media.upnp_renderer" in raw_caps:
        adapter_id = "upnp-av"
        protocol = "upnp-av"
        transport_details = _upnp_plan(operation, normalized)
    elif operation == CommandOperation.POWER_SET and {"kasa.local", "power.switch"} <= raw_caps:
        adapter_id = "kasa-local"
        protocol = "kasa"
        transport_details = _kasa_plan(operation, normalized)
    elif operation == CommandOperation.LIGHT_SET_BRIGHTNESS and {"kasa.local", "kasa.dimmer"} <= raw_caps:
        adapter_id = "kasa-local"
        protocol = "kasa"
        transport_details = _kasa_plan(operation, normalized)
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
    if adapter_id and not adapter_implemented:
        reasons.append(f"Write executor is not implemented for adapter: {adapter_id}")
    if adapter_implemented:
        reasons.append("Scoped control bearer authorization is required for execution.")

    return CommandPlan(
        device_id=device.id,
        device_name=device.display_name,
        operation=operation,
        parameters=normalized,
        adapter_id=adapter_id,
        protocol=protocol,
        policy_allowed=policy_allowed,
        adapter_implemented=adapter_implemented,
        authorization_required=True,
        executable=False,
        transport_details=transport_details,
        reasons=reasons,
    )
