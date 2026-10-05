from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .auth import authorize
from .control_policy import current_control_policy

AuthoritySource = Literal["control_token", "operator_session"]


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
    # Where the authority came from. "control_token" means a control bearer token was
    # validated; "operator_session" means a paired, CSRF-checked operator session was
    # verified and NO control token was presented. The two are never interchangeable.
    authority_source: AuthoritySource = "control_token"
    operator_session_verified: bool = False
    reasons: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _authority_is_consistent(self) -> "ControlAuthorization":
        problem = authority_inconsistency(self)
        if problem:
            raise ValueError(problem)
        return self


def authority_inconsistency(decision: ControlAuthorization) -> str | None:
    """Return why the claimed authority is self-contradictory, or None if coherent."""
    if decision.authority_source == "operator_session":
        if decision.token_valid:
            return "An operator-session authorization cannot claim a valid control token."
        if decision.allowed and not decision.operator_session_verified:
            return "An allowed operator-session authorization requires a verified operator session."
    elif decision.operator_session_verified:
        return "A control-token authorization cannot claim an operator-session verification."
    return None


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
    # Re-check coherence at the point of use: validators do not run on model_copy(update=...)
    # or attribute assignment, so a mutated authorization must still be refused here.
    problem = authority_inconsistency(decision)
    if problem:
        raise PermissionError(problem)
    if not decision.allowed:
        raise PermissionError("; ".join(decision.reasons) or "Control authorization denied.")
