from iot_discovery import registry_integrity
from iot_discovery.registry_integrity import registry_integrity_report


def issue_codes(report):
    return {item["code"] for item in report["issues"]}


def test_registry_integrity_is_clean_for_current_architecture():
    report = registry_integrity_report()
    assert report["ok"] is True
    assert report["issues"] == []
    assert {"kasa-local", "upnp-av"} <= set(report["runtime_adapters"])
    assert "homekit-local" in report["planned_only_adapters"]


def test_unknown_runtime_adapter_is_error(monkeypatch):
    monkeypatch.setattr(
        registry_integrity.control_execution,
        "control_executor_catalog",
        lambda: [{"adapter_id": "rogue", "implemented": True, "mutating": True}],
    )
    report = registry_integrity_report()
    assert report["ok"] is False
    assert "unknown_adapter_id" in issue_codes(report)


def test_executor_without_planner_is_error(monkeypatch):
    monkeypatch.setattr(
        registry_integrity.control_execution,
        "control_executor_catalog",
        lambda: [{"adapter_id": "homekit-local", "implemented": True, "mutating": True}],
    )
    report = registry_integrity_report()
    assert "executor_without_planner" in issue_codes(report)


def test_mutating_discovery_source_is_error(monkeypatch):
    monkeypatch.setattr(
        registry_integrity.discovery_registry,
        "discovery_source_catalog",
        lambda: [{"source_id": "unsafe", "uses_timeout": True, "mutating": True}],
    )
    report = registry_integrity_report()
    assert "mutating_discovery_source" in issue_codes(report)


def test_mutating_command_planner_is_error(monkeypatch):
    monkeypatch.setattr(
        registry_integrity.command_planners,
        "command_planner_catalog",
        lambda: [{"adapter_id": "kasa-local", "protocol": "kasa", "operations": [], "mutating": True}],
    )
    report = registry_integrity_report()
    assert "mutating_command_planner" in issue_codes(report)


def test_writable_state_provider_is_error(monkeypatch):
    monkeypatch.setattr(
        registry_integrity.state_providers,
        "state_provider_catalog",
        lambda: [{"provider_id": "kasa-local", "title": "Kasa", "capability": "kasa.local", "read_only": False}],
    )
    report = registry_integrity_report()
    assert "state_provider_not_read_only" in issue_codes(report)


def test_writable_probe_is_error(monkeypatch):
    monkeypatch.setattr(
        registry_integrity.adapter_probes,
        "adapter_probe_catalog",
        lambda: [{"adapter_id": "kasa-local", "implemented": True, "read_only": False}],
    )
    report = registry_integrity_report()
    assert "probe_not_read_only" in issue_codes(report)


def test_duplicate_runtime_adapter_id_is_error(monkeypatch):
    monkeypatch.setattr(
        registry_integrity.control_execution,
        "control_executor_catalog",
        lambda: [
            {"adapter_id": "upnp-av", "implemented": True, "mutating": True},
            {"adapter_id": "upnp-av", "implemented": True, "mutating": True},
        ],
    )
    report = registry_integrity_report()
    assert "duplicate_registry_id" in issue_codes(report)


def test_vendor_cloud_provider_registry_is_reported_and_closed():
    report = registry_integrity_report()
    assert report["registries"]["vendor_cloud_providers"] == ["blink"]
    assert "vendor_cloud_execution_surface_exposed" not in issue_codes(report)
    assert "vendor_cloud_control_supported" not in issue_codes(report)
    assert "vendor_cloud_raw_media_exposed" not in issue_codes(report)


def test_vendor_cloud_execution_surface_is_integrity_error(monkeypatch):
    from iot_discovery.vendor_cloud_providers import VendorCloudProviderStatus
    monkeypatch.setattr(
        registry_integrity.vendor_cloud_providers,
        "vendor_cloud_provider_catalog",
        lambda: [
            VendorCloudProviderStatus(
                provider_id="unsafe",
                title="Unsafe",
                maturity="experimental",
                execution_surface_exposed=True,
            )
        ],
    )
    report = registry_integrity_report()
    assert report["ok"] is False
    assert "vendor_cloud_execution_surface_exposed" in issue_codes(report)


def test_duplicate_vendor_cloud_provider_id_is_error(monkeypatch):
    from iot_discovery.vendor_cloud_providers import VendorCloudProviderStatus
    row = VendorCloudProviderStatus(
        provider_id="blink",
        title="Blink",
        maturity="experimental",
    )
    monkeypatch.setattr(
        registry_integrity.vendor_cloud_providers,
        "vendor_cloud_provider_catalog",
        lambda: [row, row.model_copy(deep=True)],
    )
    report = registry_integrity_report()
    assert report["ok"] is False
    assert "duplicate_vendor_cloud_provider" in issue_codes(report)
