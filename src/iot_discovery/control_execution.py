from __future__ import annotations

from collections.abc import Mapping
import asyncio
from dataclasses import dataclass
import os
from importlib import import_module
from types import MappingProxyType
from typing import Any

from .executor_authorization import ExecutorAuthorization, require_executor_authorization
from .models import DeviceRecord


class ControlExecutorNotImplemented(LookupError):
    pass


class ControlExecutorDisabled(PermissionError):
    pass


class ControlExecutionTimeout(TimeoutError):
    pass


def control_execution_deadline_seconds() -> float:
    raw = os.environ.get("IOT_DISCOVERY_CONTROL_EXECUTION_DEADLINE_SECONDS", "10")
    try:
        value = float(raw)
    except ValueError:
        return 10.0
    return min(60.0, max(1.0, value))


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
    authorization: ExecutorAuthorization,
    timeout: float = 3.0,
) -> Any:
    normalized_parameters = dict(parameters or {})
    require_executor_authorization(
        authorization,
        device,
        adapter_id,
        operation,
        normalized_parameters,
    )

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
    deadline = control_execution_deadline_seconds()
    try:
        async with asyncio.timeout(deadline):
            return await executor(
                device, operation, normalized_parameters,
                authorization=authorization, timeout=timeout,
            )
    except TimeoutError as exc:
        raise ControlExecutionTimeout(
            f"Control execution exceeded the {deadline:g}-second deadline; command outcome is uncertain."
        ) from exc
