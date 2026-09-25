from __future__ import annotations

from .adapter_probes import has_adapter_probe
from .capabilities import adapter_catalog
from .control_execution import control_executor_enabled, has_control_executor
from .command_planners import has_command_planner
from .state_providers import has_state_provider


def adapter_runtime_catalog() -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    for adapter in adapter_catalog():
        adapter_id = str(adapter["id"])
        result.append({
            **adapter,
            "probe_implemented": has_adapter_probe(adapter_id),
            "state_reader_implemented": has_state_provider(adapter_id),
            "command_planner_implemented": has_command_planner(adapter_id),
            "control_executor_implemented": has_control_executor(adapter_id),
            "control_executor_enabled": control_executor_enabled(adapter_id),
        })
    return result
