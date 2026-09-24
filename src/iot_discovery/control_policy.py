from __future__ import annotations

import os

from pydantic import BaseModel, Field


class ControlPolicy(BaseModel):
    enabled: bool = False
    allowed_adapters: set[str] = Field(default_factory=set)
    allowed_operations: set[str] = Field(default_factory=set)
    allowed_devices: set[str] = Field(default_factory=set)
    explicit_scopes_required: bool = True
    reason: str


def _csv_env(name: str) -> set[str]:
    raw = os.environ.get(name, "")
    return {item.strip() for item in raw.split(",") if item.strip()}


def current_control_policy() -> ControlPolicy:
    enabled = os.environ.get("IOT_DISCOVERY_CONTROL_ENABLED", "0") == "1"
    adapters = _csv_env("IOT_DISCOVERY_CONTROL_ADAPTERS")
    operations = _csv_env("IOT_DISCOVERY_CONTROL_OPERATIONS")
    devices = _csv_env("IOT_DISCOVERY_CONTROL_DEVICES")
    missing = []
    if enabled:
        if not adapters:
            missing.append("adapters")
        if not operations:
            missing.append("operations")
        if not devices:
            missing.append("devices")

    if not enabled:
        reason = "Mutating device control is disabled by default."
    elif missing:
        reason = "Control is enabled, but explicit scopes are incomplete: " + ", ".join(missing)
    else:
        reason = "Mutating device control is enabled with explicit device, adapter, and operation scopes."

    return ControlPolicy(
        enabled=enabled,
        allowed_adapters=adapters,
        allowed_operations=operations,
        allowed_devices=devices,
        reason=reason,
    )


def assert_write_allowed(adapter_id: str, operation: str, device_id: str) -> None:
    policy = current_control_policy()
    if not policy.enabled:
        raise PermissionError(policy.reason)
    if adapter_id not in policy.allowed_adapters:
        raise PermissionError(f"Adapter is not explicitly enabled for writes: {adapter_id}")
    if operation not in policy.allowed_operations:
        raise PermissionError(f"Operation is not explicitly enabled for writes: {operation}")
    if device_id not in policy.allowed_devices:
        raise PermissionError(f"Device is not explicitly enabled for writes: {device_id}")
