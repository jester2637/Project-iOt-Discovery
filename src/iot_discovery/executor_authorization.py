from __future__ import annotations

from typing import TypeAlias

from .control_authorization import ControlAuthorization, require_control_authorization
from .control_policy import assert_write_allowed
from .dynamic_provider_write_authorization import DynamicProviderWriteAuthorization
from .models import DeviceRecord


ExecutorAuthorization: TypeAlias = ControlAuthorization | DynamicProviderWriteAuthorization


class DynamicExecutorAuthorizationNotReady(PermissionError):
    """Raised when a preparation-only dynamic authorization reaches execution."""


def executor_authorization_mode(authorization: ExecutorAuthorization) -> str:
    if isinstance(authorization, ControlAuthorization):
        return "legacy"
    if isinstance(authorization, DynamicProviderWriteAuthorization):
        return "dynamic"
    raise TypeError("Unsupported executor authorization type.")


def _require_exact_binding(
    authorization: ExecutorAuthorization,
    device: DeviceRecord,
    adapter_id: str,
    operation: str,
    parameters: dict[str, object],
) -> None:
    if authorization.device_id != device.id:
        raise PermissionError("Control authorization is bound to a different device.")
    if authorization.adapter_id != adapter_id:
        raise PermissionError("Control authorization is bound to a different adapter.")
    if authorization.operation != operation:
        raise PermissionError("Control authorization is bound to a different operation.")
    if isinstance(authorization, DynamicProviderWriteAuthorization):
        if authorization.parameters != parameters:
            raise PermissionError(
                "Dynamic provider-write authorization is bound to different parameters."
            )


def require_executor_authorization(
    authorization: ExecutorAuthorization,
    device: DeviceRecord,
    adapter_id: str,
    operation: str,
    parameters: dict[str, object] | None = None,
) -> str:
    """Validate executor admission without collapsing legacy and dynamic authority paths.

    Legacy authorization preserves the existing token + global control-policy checks.
    Dynamic authorization is recognized as a separate type but remains fail-closed in
    v22 because v21 records preparation metadata only and carries no provider-write or
    execution authority.
    """

    normalized_parameters = dict(parameters or {})
    _require_exact_binding(
        authorization,
        device,
        adapter_id,
        operation,
        normalized_parameters,
    )

    if isinstance(authorization, ControlAuthorization):
        require_control_authorization(authorization)
        assert_write_allowed(adapter_id, operation, device.id)
        return "legacy"

    if not authorization.exact_binding:
        raise DynamicExecutorAuthorizationNotReady(
            "Dynamic provider-write authorization lacks exact receipt binding."
        )
    if not authorization.authorization_prepared:
        raise DynamicExecutorAuthorizationNotReady(
            "Dynamic provider-write authorization is not prepared."
        )
    if not authorization.provider_executor_implemented:
        raise DynamicExecutorAuthorizationNotReady(
            "Dynamic provider-write authorization has no implemented provider executor."
        )
    if authorization.generic_control_policy_reuse_allowed:
        raise DynamicExecutorAuthorizationNotReady(
            "Dynamic provider-write authorization must not reuse the generic control policy."
        )
    if authorization.legacy_control_authorization_accepted:
        raise DynamicExecutorAuthorizationNotReady(
            "Dynamic provider-write authorization must not masquerade as legacy authorization."
        )
    if authorization.provider_gate_bypass_allowed:
        raise DynamicExecutorAuthorizationNotReady(
            "Dynamic provider-write authorization must not bypass provider gates."
        )
    if not authorization.dedicated_dynamic_authorization_required:
        raise DynamicExecutorAuthorizationNotReady(
            "Dynamic provider-write authorization lost its dedicated-authority requirement."
        )

    if not authorization.provider_write_allowed or not authorization.execution_supported:
        raise DynamicExecutorAuthorizationNotReady(
            "Dynamic provider-write authorization is preparation-only; execution remains disabled."
        )
    if not authorization.execution_authority_available or not authorization.control_authority_granted:
        raise DynamicExecutorAuthorizationNotReady(
            "Dynamic provider-write authorization carries no executable control authority."
        )
    if authorization.provider_write_performed or authorization.device_mutation_performed:
        raise DynamicExecutorAuthorizationNotReady(
            "Dynamic provider-write authorization already records prohibited mutation effects."
        )

    raise DynamicExecutorAuthorizationNotReady(
        "Dynamic executor dispatch is not enabled in v22."
    )
