from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypeAlias

from .control_authorization import ControlAuthorization, require_control_authorization
from .control_policy import assert_write_allowed
from .models import DeviceRecord

if TYPE_CHECKING:
    from .dynamic_provider_write_authorization import DynamicProviderWriteAuthorization

    ExecutorAuthorization: TypeAlias = ControlAuthorization | DynamicProviderWriteAuthorization
else:
    # Keep the dynamic authorization import out of module initialization. Importing it
    # eagerly loops through dynamic evidence -> control sessions -> commands ->
    # control_execution, which is the module that imports this guard.
    ExecutorAuthorization: TypeAlias = Any


class DynamicExecutorAuthorizationNotReady(PermissionError):
    """Raised when a preparation-only dynamic authorization reaches execution."""


def _dynamic_authorization_type():
    # Lazy by design to avoid a control_execution import cycle during module loading.
    from .dynamic_provider_write_authorization import DynamicProviderWriteAuthorization

    return DynamicProviderWriteAuthorization


def executor_authorization_mode(authorization: ExecutorAuthorization) -> str:
    if isinstance(authorization, ControlAuthorization):
        return "legacy"
    if isinstance(authorization, _dynamic_authorization_type()):
        return "dynamic"
    raise TypeError("Unsupported executor authorization type.")


def _require_exact_binding(
    authorization: ExecutorAuthorization,
    device: DeviceRecord,
    adapter_id: str,
    operation: str,
    parameters: dict[str, object],
    *,
    dynamic: bool,
) -> None:
    if authorization.device_id != device.id:
        raise PermissionError("Control authorization is bound to a different device.")
    if authorization.adapter_id != adapter_id:
        raise PermissionError("Control authorization is bound to a different adapter.")
    if authorization.operation != operation:
        raise PermissionError("Control authorization is bound to a different operation.")
    if dynamic and authorization.parameters != parameters:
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

    mode = executor_authorization_mode(authorization)
    normalized_parameters = dict(parameters or {})
    _require_exact_binding(
        authorization,
        device,
        adapter_id,
        operation,
        normalized_parameters,
        dynamic=(mode == "dynamic"),
    )

    if mode == "legacy":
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
