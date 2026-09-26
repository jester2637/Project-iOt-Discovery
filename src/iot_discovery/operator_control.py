from __future__ import annotations

import os
from pydantic import BaseModel, Field

from .auth import authorize
from .control_authorization import ControlAuthorization
from .control_policy import current_control_policy
from .control_sessions import SafeControlProfile, safe_control_profile


class OperatorControlPolicy(BaseModel):
    enabled: bool = False
    allowed_profiles: set[str] = Field(default_factory=set)
    explicit_profile_scope_required: bool = True
    reason: str


class OperatorControlDecision(BaseModel):
    profile_id: str
    allowed: bool = False
    broker_enabled: bool = False
    profile_registered: bool = False
    profile_allowed: bool = False
    control_token_configured: bool = False
    global_control_enabled: bool = False
    device_scope_allowed: bool = False
    adapter_scope_allowed: bool = False
    operation_scope_allowed: bool = False
    reasons: list[str] = Field(default_factory=list)


def _csv_env(name: str) -> set[str]:
    return {item.strip() for item in os.environ.get(name, "").split(",") if item.strip()}


def current_operator_control_policy() -> OperatorControlPolicy:
    enabled = os.environ.get("IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED", "0") == "1"
    allowed_profiles = _csv_env("IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES")
    if not enabled:
        reason = "Operator physical control is disabled by default."
    elif not allowed_profiles:
        reason = "Operator physical control is enabled, but no safe-control profiles are allowed."
    else:
        reason = "Operator physical control is enabled for explicitly allowed safe-control profiles."
    return OperatorControlPolicy(
        enabled=enabled,
        allowed_profiles=allowed_profiles,
        reason=reason,
    )


def evaluate_operator_control_authorization(profile_id: str) -> OperatorControlDecision:
    broker = current_operator_control_policy()
    control = current_control_policy()
    control_auth = authorize("control", None)
    reasons: list[str] = []
    try:
        profile = safe_control_profile(profile_id)
        registered = True
    except KeyError:
        profile = None
        registered = False
        reasons.append("Safe-control profile is not registered.")

    profile_allowed = profile_id in broker.allowed_profiles
    if not broker.enabled:
        reasons.append(broker.reason)
    elif not profile_allowed:
        reasons.append(f"Safe-control profile is not enabled for operator control: {profile_id}")
    if not control_auth.configured:
        reasons.append(control_auth.reason)
    if not control.enabled:
        reasons.append(control.reason)

    device_allowed = bool(profile and profile.device_id in control.allowed_devices)
    adapter_allowed = bool(profile and profile.adapter_id in control.allowed_adapters)
    operation_allowed = bool(profile and profile.operation in control.allowed_operations)
    if profile and control.enabled and not device_allowed:
        reasons.append(f"Device is not explicitly enabled for writes: {profile.device_id}")
    if profile and control.enabled and not adapter_allowed:
        reasons.append(f"Adapter is not explicitly enabled for writes: {profile.adapter_id}")
    if profile and control.enabled and not operation_allowed:
        reasons.append(f"Operation is not explicitly enabled for writes: {profile.operation}")

    allowed = bool(
        broker.enabled
        and registered
        and profile_allowed
        and control_auth.configured
        and control.enabled
        and device_allowed
        and adapter_allowed
        and operation_allowed
    )
    return OperatorControlDecision(
        profile_id=profile_id,
        allowed=allowed,
        broker_enabled=broker.enabled,
        profile_registered=registered,
        profile_allowed=profile_allowed,
        control_token_configured=control_auth.configured,
        global_control_enabled=control.enabled,
        device_scope_allowed=device_allowed,
        adapter_scope_allowed=adapter_allowed,
        operation_scope_allowed=operation_allowed,
        reasons=reasons,
    )


def broker_control_authorization(
    profile: SafeControlProfile,
    operation: str,
) -> ControlAuthorization:
    decision = evaluate_operator_control_authorization(profile.profile_id)
    control = current_control_policy()
    operation_allowed = operation in control.allowed_operations
    if not decision.allowed or not operation_allowed:
        reasons = list(decision.reasons)
        if not operation_allowed:
            reasons.append(f"Operation is not explicitly enabled for writes: {operation}")
        raise PermissionError("; ".join(reasons) or "Operator control authorization denied.")
    return ControlAuthorization(
        device_id=profile.device_id,
        adapter_id=profile.adapter_id,
        operation=operation,
        allowed=True,
        token_configured=True,
        token_valid=True,
        policy_enabled=True,
        device_allowed=True,
        adapter_allowed=True,
        operation_allowed=True,
        reasons=["Server-side operator broker authorization accepted."],
    )
