"""Operator quick control: direct, allowlisted light and media actions for the phone dashboard.

This is deliberately narrower than safe-control profiles. It only admits a fixed set
of low-risk operations, only on devices the appliance already allows for writes
(IOT_DISCOVERY_CONTROL_DEVICES / _ADAPTERS / _OPERATIONS), and only behind a paired
operator session. It is disabled unless IOT_DISCOVERY_OPERATOR_QUICK_CONTROL_ENABLED=1.
"""
from __future__ import annotations

import os
from typing import Any

from .auth import authorize
from .command_planners import match_command_planner
from .control_authorization import ControlAuthorization
from .control_policy import current_control_policy
from .models import DeviceRecord
from .operator_sessions import OperatorSessionStatus

QUICK_OPERATIONS: tuple[str, ...] = (
    "power.set",
    "light.set_brightness",
    "media.set_volume",
    "media.play",
    "media.pause",
    "media.stop",
)

# Normalized live-state keys worth showing on a control card, per quick operation.
QUICK_STATE_KEYS: tuple[str, ...] = (
    "power.on",
    "light.brightness",
    "media.volume",
    "media.transport_state",
)


def quick_control_enabled() -> bool:
    return os.environ.get("IOT_DISCOVERY_OPERATOR_QUICK_CONTROL_ENABLED", "0") == "1"


def quick_control_blockers() -> list[str]:
    blockers: list[str] = []
    if not quick_control_enabled():
        blockers.append("Operator quick control is disabled by default.")
    auth = authorize("control", None)
    if not auth.configured:
        blockers.append(auth.reason)
    policy = current_control_policy()
    if not policy.enabled:
        blockers.append(policy.reason)
    return blockers


def _planner_adapter(device: DeviceRecord, operation: str) -> str | None:
    try:
        planner = match_command_planner(device, operation)
    except (LookupError, PermissionError, ValueError):
        return None
    return planner.adapter_id if planner else None


def describe_quick_controls(device: DeviceRecord) -> dict[str, Any] | None:
    """Return the quick controls this device exposes, or None when it has none."""
    policy = current_control_policy()
    if not policy.enabled or device.id not in policy.allowed_devices:
        return None
    controls: list[dict[str, str]] = []
    for operation in QUICK_OPERATIONS:
        if operation not in policy.allowed_operations:
            continue
        adapter_id = _planner_adapter(device, operation)
        if adapter_id and adapter_id in policy.allowed_adapters:
            controls.append({"operation": operation, "adapter_id": adapter_id})
    if not controls:
        return None
    operations = {item["operation"] for item in controls}
    kind = "tv" if operations & {"media.set_volume", "media.play", "media.pause", "media.stop"} else (
        "dimmer" if "light.set_brightness" in operations else "switch"
    )
    return {"kind": kind, "controls": controls}


def quick_control_authorization(
    device: DeviceRecord,
    adapter_id: str,
    operation: str,
    session: OperatorSessionStatus,
) -> ControlAuthorization:
    """Authorize one quick action on behalf of a verified operator session.

    The authority is the operator session itself, recorded explicitly as such. No control
    bearer token is presented, so ``token_valid`` stays False; the appliance's control
    token must still be configured (a deployment prerequisite shared with the broker).
    Raises PermissionError with every reason when any gate is closed.
    """
    reasons = quick_control_blockers()
    if not session.authenticated:
        reasons.append(session.reason or "Operator session is not authenticated.")
    if operation not in QUICK_OPERATIONS:
        reasons.append(f"Operation is not available for quick control: {operation}")
    policy = current_control_policy()
    if policy.enabled:
        if device.id not in policy.allowed_devices:
            reasons.append(f"Device is not explicitly enabled for writes: {device.id}")
        if adapter_id not in policy.allowed_adapters:
            reasons.append(f"Adapter is not explicitly enabled for writes: {adapter_id}")
        if operation not in policy.allowed_operations:
            reasons.append(f"Operation is not explicitly enabled for writes: {operation}")
    if reasons:
        raise PermissionError("; ".join(reasons))
    return ControlAuthorization(
        device_id=device.id,
        adapter_id=adapter_id,
        operation=operation,
        allowed=True,
        token_configured=authorize("control", None).configured,
        token_valid=False,
        policy_enabled=True,
        device_allowed=True,
        adapter_allowed=True,
        operation_allowed=True,
        authority_source="operator_session",
        operator_session_verified=True,
        reasons=["Verified operator session authorized this quick-control action."],
    )
