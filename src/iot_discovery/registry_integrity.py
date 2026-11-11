from __future__ import annotations

from collections import Counter
from typing import Any

from . import adapter_probes, command_planners, control_execution, discovery_registry, state_providers, vendor_cloud_providers
from .capabilities import adapter_catalog


def _duplicates(values: list[str]) -> list[str]:
    counts = Counter(values)
    return sorted(value for value, count in counts.items() if count > 1)


def registry_integrity_report() -> dict[str, Any]:
    canonical_rows = adapter_catalog()
    canonical_ids = [str(item["id"]) for item in canonical_rows]
    canonical = set(canonical_ids)

    probe_rows = adapter_probes.adapter_probe_catalog()
    state_rows = state_providers.state_provider_catalog()
    planner_rows = command_planners.command_planner_catalog()
    executor_rows = control_execution.control_executor_catalog()
    discovery_rows = discovery_registry.discovery_source_catalog()
    vendor_cloud_rows = vendor_cloud_providers.vendor_cloud_provider_catalog()

    registries = {
        "probes": sorted(str(item["adapter_id"]) for item in probe_rows),
        "state_providers": sorted(str(item["provider_id"]) for item in state_rows),
        "command_planners": sorted(str(item["adapter_id"]) for item in planner_rows),
        "control_executors": sorted(str(item["adapter_id"]) for item in executor_rows),
        "discovery_sources": sorted(str(item["source_id"]) for item in discovery_rows),
        "vendor_cloud_providers": sorted(str(item.provider_id) for item in vendor_cloud_rows),
    }
    issues: list[dict[str, str]] = []

    for duplicate in _duplicates(canonical_ids):
        issues.append({
            "severity": "error",
            "code": "duplicate_canonical_adapter",
            "registry": "adapter_catalog",
            "item_id": duplicate,
            "detail": f"Canonical adapter ID is duplicated: {duplicate}",
        })

    for registry_name in ("probes", "state_providers", "command_planners", "control_executors"):
        for duplicate in _duplicates(registries[registry_name]):
            issues.append({
                "severity": "error",
                "code": "duplicate_registry_id",
                "registry": registry_name,
                "item_id": duplicate,
                "detail": f"Registry contains duplicate adapter ID: {duplicate}",
            })
        for adapter_id in registries[registry_name]:
            if adapter_id not in canonical:
                issues.append({
                    "severity": "error",
                    "code": "unknown_adapter_id",
                    "registry": registry_name,
                    "item_id": adapter_id,
                    "detail": f"Registry references adapter not present in canonical catalog: {adapter_id}",
                })

    planner_ids = set(registries["command_planners"])
    for adapter_id in registries["control_executors"]:
        if adapter_id not in planner_ids:
            issues.append({
                "severity": "error",
                "code": "executor_without_planner",
                "registry": "control_executors",
                "item_id": adapter_id,
                "detail": f"Control executor has no registered command planner: {adapter_id}",
            })

    for item in probe_rows:
        if not bool(item.get("read_only")):
            adapter_id = str(item["adapter_id"])
            issues.append({
                "severity": "error",
                "code": "probe_not_read_only",
                "registry": "probes",
                "item_id": adapter_id,
                "detail": f"Adapter probe must be read-only: {adapter_id}",
            })

    for item in discovery_rows:
        if bool(item.get("mutating")):
            source_id = str(item["source_id"])
            issues.append({
                "severity": "error",
                "code": "mutating_discovery_source",
                "registry": "discovery_sources",
                "item_id": source_id,
                "detail": f"Discovery source must be non-mutating: {source_id}",
            })

    for item in planner_rows:
        if bool(item.get("mutating")):
            adapter_id = str(item["adapter_id"])
            issues.append({
                "severity": "error",
                "code": "mutating_command_planner",
                "registry": "command_planners",
                "item_id": adapter_id,
                "detail": f"Command planner must be non-mutating: {adapter_id}",
            })

    for item in state_rows:
        if not bool(item.get("read_only")):
            provider_id = str(item["provider_id"])
            issues.append({
                "severity": "error",
                "code": "state_provider_not_read_only",
                "registry": "state_providers",
                "item_id": provider_id,
                "detail": f"State provider must be read-only: {provider_id}",
            })

    for duplicate in _duplicates(registries["vendor_cloud_providers"]):
        issues.append({
            "severity": "error",
            "code": "duplicate_vendor_cloud_provider",
            "registry": "vendor_cloud_providers",
            "item_id": duplicate,
            "detail": f"Vendor-cloud provider ID is duplicated: {duplicate}",
        })

    for item in vendor_cloud_rows:
        provider_id = str(item.provider_id)
        if item.execution_surface_exposed:
            issues.append({
                "severity": "error",
                "code": "vendor_cloud_execution_surface_exposed",
                "registry": "vendor_cloud_providers",
                "item_id": provider_id,
                "detail": f"Vendor-cloud provider exposes an execution surface: {provider_id}",
            })
        if item.control_supported:
            issues.append({
                "severity": "error",
                "code": "vendor_cloud_control_supported",
                "registry": "vendor_cloud_providers",
                "item_id": provider_id,
                "detail": f"Vendor-cloud provider unexpectedly supports control: {provider_id}",
            })
        if item.raw_media_exposed:
            issues.append({
                "severity": "error",
                "code": "vendor_cloud_raw_media_exposed",
                "registry": "vendor_cloud_providers",
                "item_id": provider_id,
                "detail": f"Vendor-cloud provider unexpectedly exposes raw media: {provider_id}",
            })

    implemented = set().union(
        set(registries["probes"]),
        set(registries["state_providers"]),
        set(registries["command_planners"]),
        set(registries["control_executors"]),
    )
    return {
        "ok": not any(item["severity"] == "error" for item in issues),
        "canonical_adapters": sorted(canonical),
        "runtime_adapters": sorted(implemented),
        "planned_only_adapters": sorted(canonical - implemented),
        "registries": registries,
        "issues": issues,
    }
