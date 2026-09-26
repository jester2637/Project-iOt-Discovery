from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from importlib import import_module
from types import MappingProxyType
from typing import Any

from .models import DeviceRecord


class CommandPlannerAmbiguous(ValueError):
    pass


@dataclass(frozen=True)
class CommandPlannerOperationSpec:
    operation: str
    required_capabilities: frozenset[str]


@dataclass(frozen=True)
class CommandPlannerSpec:
    adapter_id: str
    protocol: str
    operations: tuple[CommandPlannerOperationSpec, ...]
    module: str
    callable_name: str
    mutating: bool = False


def _op(operation: str, *capabilities: str) -> CommandPlannerOperationSpec:
    return CommandPlannerOperationSpec(
        operation=operation,
        required_capabilities=frozenset(value.lower() for value in capabilities),
    )


_COMMAND_PLANNERS: Mapping[str, CommandPlannerSpec] = MappingProxyType({
    "kasa-local": CommandPlannerSpec(
        adapter_id="kasa-local",
        protocol="kasa",
        operations=(
            _op("power.set", "kasa.local", "power.switch"),
            _op("light.set_brightness", "kasa.local", "kasa.dimmer"),
        ),
        module="iot_discovery.command_planners",
        callable_name="_plan_kasa",
    ),
    "upnp-av": CommandPlannerSpec(
        adapter_id="upnp-av",
        protocol="upnp-av",
        operations=(
            _op("media.set_volume", "media.upnp_renderer"),
            _op("media.play", "media.upnp_renderer"),
            _op("media.pause", "media.upnp_renderer"),
            _op("media.stop", "media.upnp_renderer"),
        ),
        module="iot_discovery.command_planners",
        callable_name="_plan_upnp",
    ),
})


def has_command_planner(adapter_id: str | None) -> bool:
    return bool(adapter_id and adapter_id in _COMMAND_PLANNERS)


def command_planner_catalog() -> list[dict[str, object]]:
    return [
        {
            "adapter_id": spec.adapter_id,
            "protocol": spec.protocol,
            "operations": sorted(item.operation for item in spec.operations),
            "mutating": spec.mutating,
        }
        for spec in sorted(_COMMAND_PLANNERS.values(), key=lambda item: item.adapter_id)
    ]


def match_command_planner(
    device: DeviceRecord,
    operation: str,
) -> CommandPlannerSpec | None:
    capabilities = {value.lower() for value in device.capabilities}
    matches: list[CommandPlannerSpec] = []
    for spec in _COMMAND_PLANNERS.values():
        for candidate in spec.operations:
            if candidate.operation == operation and candidate.required_capabilities <= capabilities:
                matches.append(spec)
                break
    if len(matches) > 1:
        adapters = ", ".join(sorted(spec.adapter_id for spec in matches))
        raise CommandPlannerAmbiguous(
            f"Multiple command planners match {operation}: {adapters}"
        )
    if not matches:
        return None
    match = matches[0]
    if match.mutating:
        raise PermissionError(
            f"Command planner is marked mutating and cannot run: {match.adapter_id}"
        )
    return match


def build_transport_plan(
    planner: CommandPlannerSpec,
    operation: str,
    parameters: dict[str, Any],
) -> dict[str, Any]:
    if planner.mutating:
        raise PermissionError(
            f"Command planner is marked mutating and cannot run: {planner.adapter_id}"
        )
    module = import_module(planner.module)
    builder = getattr(module, planner.callable_name)
    return builder(operation, parameters)


def _plan_upnp(operation: str, parameters: dict[str, Any]) -> dict[str, Any]:
    if operation == "media.set_volume":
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
        "media.play": "Play",
        "media.pause": "Pause",
        "media.stop": "Stop",
    }.get(operation)
    if action is None:
        raise ValueError(f"Unsupported UPnP operation: {operation}")
    arguments = {"InstanceID": "0"}
    if operation == "media.play":
        arguments["Speed"] = "1"
    return {
        "service_type": "urn:schemas-upnp-org:service:AVTransport:1",
        "action": action,
        "arguments": arguments,
    }


def _plan_kasa(operation: str, parameters: dict[str, Any]) -> dict[str, Any]:
    if operation == "power.set":
        return {
            "method": "turn_on" if parameters["on"] else "turn_off",
            "arguments": {},
        }
    if operation == "light.set_brightness":
        return {
            "method": "set_brightness",
            "arguments": {"brightness": parameters["brightness"]},
        }
    raise ValueError(f"Unsupported Kasa operation: {operation}")


def device_command_operation_catalog(device: DeviceRecord) -> list[dict[str, object]]:
    """Describe planner-backed operations matched by the device's capabilities."""
    capabilities = {value.lower() for value in device.capabilities}
    rows: list[dict[str, object]] = []
    for spec in _COMMAND_PLANNERS.values():
        if spec.mutating:
            continue
        for operation in spec.operations:
            if operation.required_capabilities <= capabilities:
                rows.append({
                    "operation": operation.operation,
                    "adapter_id": spec.adapter_id,
                    "protocol": spec.protocol,
                    "required_capabilities": sorted(operation.required_capabilities),
                    "planner_mutating": spec.mutating,
                })
    return sorted(rows, key=lambda item: (str(item["adapter_id"]), str(item["operation"])))
