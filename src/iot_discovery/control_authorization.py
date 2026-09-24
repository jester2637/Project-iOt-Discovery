from __future__ import annotations

from pydantic import BaseModel, Field

from .auth import authorize
from .control_policy import current_control_policy


class ControlAuthorization(BaseModel):
    device_id: str
    adapter_id: str
    operation: str
    allowed: bool = False
    token_configured: bool = False
    token_valid: bool = False
    policy_enabled: bool = False
    device_allowed: bool = False
    adapter_allowed: bool = False
    operation_allowed: bool = False
    reasons: list[str] = Field(default_factory=list)


def evaluate_control_authorization(
    device_id: str,
    adapter_id: str,
    operation: str,
    authorization: str | None,
) -> ControlAuthorization:
    auth = authorize("control", authorization)
    policy = current_control_policy()
    device_allowed = device_id in policy.allowed_devices
    adapter_allowed = adapter_id in policy.allowed_adapters
    operation_allowed = operation in policy.allowed_operations

    reasons: list[str] = []
    if not auth.configured:
        reasons.append(auth.reason)
    elif not auth.allowed:
        reasons.append(auth.reason)
    if not policy.enabled:
        reasons.append(policy.reason)
    if policy.enabled and not device_allowed:
        reasons.append(f"Device is not explicitly enabled for writes: {device_id}")
    if policy.enabled and not adapter_allowed:
        reasons.append(f"Adapter is not explicitly enabled for writes: {adapter_id}")
    if policy.enabled and not operation_allowed:
        reasons.append(f"Operation is not explicitly enabled for writes: {operation}")

    allowed = bool(
        auth.allowed
        and policy.enabled
        and device_allowed
        and adapter_allowed
        and operation_allowed
    )
    return ControlAuthorization(
        device_id=device_id,
        adapter_id=adapter_id,
        operation=operation,
        allowed=allowed,
        token_configured=auth.configured,
        token_valid=auth.allowed,
        policy_enabled=policy.enabled,
        device_allowed=device_allowed,
        adapter_allowed=adapter_allowed,
        operation_allowed=operation_allowed,
        reasons=reasons,
    )


def require_control_authorization(decision: ControlAuthorization) -> None:
    if not decision.allowed:
        raise PermissionError("; ".join(decision.reasons) or "Control authorization denied.")
