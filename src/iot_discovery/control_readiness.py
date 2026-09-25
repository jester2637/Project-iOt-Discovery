from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .auth import authorize
from .commands import plan_device_command
from .control_execution import control_executor_enabled, has_control_executor
from .control_policy import current_control_policy
from .live_state import DeviceLiveState
from .models import DeviceRecord


class ControlReadiness(BaseModel):
    device_id: str
    device_name: str
    operation: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    adapter_id: str | None = None
    protocol: str | None = None
    ip_addresses: list[str] = Field(default_factory=list)
    mac_addresses: list[str] = Field(default_factory=list)
    identity_ready: bool = False
    expected_ip: str | None = None
    expected_ip_matches: bool | None = None
    expected_mac: str | None = None
    expected_mac_matches: bool | None = None
    state_key: str | None = None
    current_value: Any = None
    desired_value: Any = None
    state_source: str | None = None
    state_fresh: bool = False
    state_age_seconds: float | None = None
    change_needed: bool | None = None
    executor_implemented: bool = False
    executor_enabled: bool = False
    global_control_enabled: bool = False
    device_scope_allowed: bool = False
    adapter_scope_allowed: bool = False
    operation_scope_allowed: bool = False
    control_token_configured: bool = False
    grant_required: bool = True
    activation_ready: bool = False
    blockers: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def _state_intent(operation: str, parameters: dict[str, Any]) -> tuple[str | None, Any]:
    if operation == "power.set":
        return "power.on", parameters.get("on")
    if operation == "light.set_brightness":
        return "light.brightness", parameters.get("brightness")
    if operation == "media.set_volume":
        return "media.volume", parameters.get("volume")
    return None, None


def _identity_ready(device: DeviceRecord, adapter_id: str | None) -> bool:
    if not adapter_id:
        return False
    if adapter_id == "kasa-local":
        return bool(
            "kasa.local" in device.capabilities
            and any(":" not in value for value in device.ip_addresses)
            and device.mac_addresses
        )
    return True

def assess_control_readiness(
    device: DeviceRecord,
    operation: str,
    parameters: dict[str, Any],
    live: DeviceLiveState,
    *,
    expected_ip: str | None = None,
    expected_mac: str | None = None,
) -> ControlReadiness:
    plan = plan_device_command(device, operation, parameters)
    policy = current_control_policy()
    auth = authorize("control", None)
    state_key, desired = _state_intent(operation, plan.parameters)
    field = live.fields.get(state_key) if state_key else None

    identity_ready = _identity_ready(device, plan.adapter_id)
    ip_match = None if expected_ip is None else expected_ip in device.ip_addresses
    mac_match = None if expected_mac is None else expected_mac.lower() in {value.lower() for value in device.mac_addresses}
    executor_implemented = has_control_executor(plan.adapter_id)
    executor_enabled = control_executor_enabled(plan.adapter_id)
    device_scope_allowed = device.id in policy.allowed_devices
    adapter_scope_allowed = bool(plan.adapter_id and plan.adapter_id in policy.allowed_adapters)
    operation_scope_allowed = operation in policy.allowed_operations
    state_fresh = bool(field and field.fresh)
    change_needed = None if field is None or state_key is None else field.value != desired

    blockers: list[str] = []
    notes: list[str] = []
    if not plan.adapter_id:
        blockers.append("No control adapter matches this command intent.")
    if not identity_ready:
        blockers.append("Device identity/address evidence is insufficient for safe control.")
    if ip_match is False:
        blockers.append(f"Expected canary IP is not present on this device: {expected_ip}")
    if mac_match is False:
        blockers.append(f"Expected canary MAC is not present on this device: {expected_mac}")
    if state_key and field is None:
        blockers.append(f"Required current-state field is unavailable: {state_key}")
    elif state_key and not state_fresh:
        blockers.append(f"Required current-state field is stale: {state_key}")
    if not executor_implemented:
        blockers.append(f"Control executor is not implemented for adapter: {plan.adapter_id}")
    elif not executor_enabled:
        blockers.append(f"Control executor is disabled by provider gate: {plan.adapter_id}")
    if not policy.enabled:
        blockers.append(policy.reason)
    if not device_scope_allowed:
        blockers.append(f"Device is not explicitly enabled for writes: {device.id}")
    if plan.adapter_id and not adapter_scope_allowed:
        blockers.append(f"Adapter is not explicitly enabled for writes: {plan.adapter_id}")
    if not operation_scope_allowed:
        blockers.append(f"Operation is not explicitly enabled for writes: {operation}")
    if not auth.configured:
        blockers.append("Control Bearer token is not configured.")
    if change_needed is False:
        notes.append("Requested target already matches current fresh state; no physical change would be observable.")
    if state_key is None:
        notes.append("This operation has no normalized state key for pre-change comparison.")

    activation_ready = not blockers and change_needed is not False
    return ControlReadiness(
        device_id=device.id,
        device_name=device.display_name,
        operation=operation,
        parameters=plan.parameters,
        adapter_id=plan.adapter_id,
        protocol=plan.protocol,
        ip_addresses=sorted(device.ip_addresses),
        mac_addresses=sorted(device.mac_addresses),
        identity_ready=identity_ready,
        expected_ip=expected_ip,
        expected_ip_matches=ip_match,
        expected_mac=expected_mac,
        expected_mac_matches=mac_match,
        state_key=state_key,
        current_value=field.value if field else None,
        desired_value=desired,
        state_source=field.source if field else None,
        state_fresh=state_fresh,
        state_age_seconds=field.age_seconds if field else None,
        change_needed=change_needed,
        executor_implemented=executor_implemented,
        executor_enabled=executor_enabled,
        global_control_enabled=policy.enabled,
        device_scope_allowed=device_scope_allowed,
        adapter_scope_allowed=adapter_scope_allowed,
        operation_scope_allowed=operation_scope_allowed,
        control_token_configured=auth.configured,
        grant_required=True,
        activation_ready=activation_ready,
        blockers=blockers,
        notes=notes,
    )
