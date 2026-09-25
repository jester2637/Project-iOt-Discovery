from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import os
from importlib import import_module
from types import MappingProxyType
from typing import Any

from .control_authorization import ControlAuthorization, require_control_authorization
from .control_policy import assert_write_allowed
from .models import DeviceRecord


class ControlExecutorNotImplemented(LookupError):
    pass


class ControlExecutorDisabled(PermissionError):
    pass


@dataclass(frozen=True)
class ControlExecutorSpec:
    adapter_id: str
    module: str
    callable_name: str
    enable_env: str | None = None


_EXECUTORS: Mapping[str, ControlExecutorSpec] = MappingProxyType({
    "kasa-local": ControlExecutorSpec(
        "kasa-local", "iot_discovery.kasa_runtime", "execute_kasa_command",
        enable_env="IOT_DISCOVERY_KASA_WRITE_ENABLED",
    ),
    "upnp-av": ControlExecutorSpec(
        "upnp-av", "iot_discovery.upnp_runtime", "execute_upnp_av_command"
    ),
})


def has_control_executor(adapter_id: str | None) -> bool:
    return bool(adapter_id and adapter_id in _EXECUTORS)


def control_executor_enabled(adapter_id: str | None) -> bool:
    if not adapter_id:
        return False
    spec = _EXECUTORS.get(adapter_id)
    if spec is None:
        return False
    if not spec.enable_env:
        return True
    return os.environ.get(spec.enable_env, "0").strip().lower() in {"1", "true", "yes", "on"}


def control_executor_catalog() -> list[dict[str, object]]:
    return [
        {
            "adapter_id": spec.adapter_id,
            "implemented": True,
            "enabled": control_executor_enabled(spec.adapter_id),
            "enable_env": spec.enable_env,
            "mutating": True,
        }
        for spec in sorted(_EXECUTORS.values(), key=lambda item: item.adapter_id)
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
    assert_write_allowed(adapter_id, operation, device.id)

    spec = _EXECUTORS.get(adapter_id)
    if spec is None:
        raise ControlExecutorNotImplemented(
            f"Control executor is not implemented for adapter: {adapter_id}"
        )
    if not control_executor_enabled(adapter_id):
        raise ControlExecutorDisabled(
            f"Control executor is disabled by provider gate: {adapter_id}"
        )
    module = import_module(spec.module)
    executor = getattr(module, spec.callable_name)
    return await executor(
        device,
        operation,
        parameters or {},
        authorization=authorization,
        timeout=timeout,
    )
