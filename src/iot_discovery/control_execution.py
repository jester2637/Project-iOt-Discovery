from __future__ import annotations

from collections.abc import Mapping
from importlib import import_module
from types import MappingProxyType
from typing import Any

from .control_authorization import ControlAuthorization, require_control_authorization
from .models import DeviceRecord


class ControlExecutorNotImplemented(LookupError):
    pass


_EXECUTORS: Mapping[str, tuple[str, str]] = MappingProxyType({
    "upnp-av": ("iot_discovery.upnp_runtime", "execute_upnp_av_command"),
})


def has_control_executor(adapter_id: str | None) -> bool:
    return bool(adapter_id and adapter_id in _EXECUTORS)


def control_executor_catalog() -> list[dict[str, object]]:
    return [
        {
            "adapter_id": adapter_id,
            "implemented": True,
            "mutating": True,
        }
        for adapter_id in sorted(_EXECUTORS)
    ]


async def execute_control_command(
    device: DeviceRecord,
    adapter_id: str,
    operation: str,
    parameters: dict[str, Any] | None = None,
    *,
    authorization: ControlAuthorization,
    timeout: float = 3.0,
) -> Any:
    if authorization.device_id != device.id:
        raise PermissionError("Control authorization is bound to a different device.")
    if authorization.adapter_id != adapter_id:
        raise PermissionError("Control authorization is bound to a different adapter.")
    if authorization.operation != operation:
        raise PermissionError("Control authorization is bound to a different operation.")
    require_control_authorization(authorization)

    target = _EXECUTORS.get(adapter_id)
    if target is None:
        raise ControlExecutorNotImplemented(
            f"Control executor is not implemented for adapter: {adapter_id}"
        )
    module_name, callable_name = target
    module = import_module(module_name)
    executor = getattr(module, callable_name)
    return await executor(
        device,
        operation,
        parameters or {},
        authorization=authorization,
        timeout=timeout,
    )
