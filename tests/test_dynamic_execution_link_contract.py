import asyncio
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.dynamic_execution_link_contract import build_dynamic_execution_link_contracts
from iot_discovery.dynamic_profile_readiness import (
    DynamicExecutableProfileReadiness,
    DynamicExecutableProfileReadinessSet,
)
from iot_discovery.mcp_api import create_mcp_server


def readiness(*, current=True):
    item = DynamicExecutableProfileReadiness(
        profile_id="dynamic-link-test",
        registration_contract_id="registration-link-test",
        promotion_record_id="promotion-record-link-test",
        candidate_profile_id="candidate-link-test",
        device_id="switch-link-test",
        adapter_id="kasa-local",
        operation="power.set",
        current_registration_contract=current,
        evidence_match=current,
        structural_match=current,
        runtime_baseline_ready=current,
        runtime_baseline_matches_registered_state=current,
        blockers=[] if current else ["dynamic profile drift"],
        current=current,
    )
    return DynamicExecutableProfileReadinessSet(
        profile_count=1,
        current_count=int(current),
        blocked_count=int(not current),
        profiles=[item],
    )


def test_current_dynamic_profile_still_has_no_execution_link_support():
    result = build_dynamic_execution_link_contracts(
        readiness(current=True),
        physical_control_enabled=False,
        control_scopes_empty=True,
        operator_broker_enabled=False,
        operator_lease_active=False,
    )
    assert result.contract_count == 1
    assert result.execution_link_supported is False
    assert result.execution_lookup_linked is False
    contract = result.contracts[0]
    items = {item.key: item for item in contract.prerequisites}
    assert items["dynamic_profile.current"].satisfied is True
    assert items["link.runtime_revalidation"].satisfied is True
    assert items["link.explicit_operator_authorization"].implemented is False
    assert items["link.audited_lookup_link"].implemented is False
    assert items["link.audited_unlink"].implemented is False
    assert items["safety.physical_control_disabled"].satisfied is True
    assert contract.execution_link_ready is False
    assert contract.armable is False
    assert contract.control_authority_granted is False


def test_link_contract_fails_closed_when_control_safety_gates_are_open():
    result = build_dynamic_execution_link_contracts(
        readiness(current=True),
        physical_control_enabled=True,
        control_scopes_empty=False,
        operator_broker_enabled=True,
        operator_lease_active=True,
    )
    contract = result.contracts[0]
    items = {item.key: item for item in contract.prerequisites}
    assert items["safety.physical_control_disabled"].satisfied is False
    assert items["safety.control_scopes_empty"].satisfied is False
    assert items["safety.operator_broker_disabled"].satisfied is False
    assert items["safety.operator_lease_inactive"].satisfied is False
    assert contract.execution_link_ready is False
    assert len(contract.blockers) >= 7


def test_stale_dynamic_profile_blocks_runtime_revalidation():
    contract = build_dynamic_execution_link_contracts(
        readiness(current=False),
        physical_control_enabled=False,
        control_scopes_empty=True,
        operator_broker_enabled=False,
        operator_lease_active=False,
    ).contracts[0]
    items = {item.key: item for item in contract.prerequisites}
    assert contract.dynamic_profile_current is False
    assert items["dynamic_profile.current"].satisfied is False
    assert items["link.runtime_revalidation"].satisfied is False
    assert contract.execution_link_ready is False


def test_rest_execution_link_contract_is_get_only(monkeypatch):
    async def current_readiness():
        return readiness(current=True)

    monkeypatch.setattr(app_module, "_current_dynamic_executable_profile_readiness", current_readiness)
    monkeypatch.setattr(
        app_module, "current_control_policy",
        lambda: SimpleNamespace(
            enabled=False, allowed_devices=set(), allowed_adapters=set(), allowed_operations=set()
        ),
    )
    monkeypatch.setattr(
        app_module, "current_operator_control_policy",
        lambda: SimpleNamespace(enabled=False),
    )
    monkeypatch.setattr(
        app_module, "current_operator_control_lease",
        lambda: SimpleNamespace(active=False),
    )
    with TestClient(app) as client:
        response = client.get("/dynamic-executable-profile-execution-link-prerequisites")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200
    payload = response.json()
    assert payload["contract_count"] == 1
    assert payload["execution_link_supported"] is False
    assert set(schema["paths"]["/dynamic-executable-profile-execution-link-prerequisites"]) == {"get"}
    assert "/operator/dynamic-executable-profile-execution-link-prerequisites" not in schema["paths"]


def test_mcp_exposes_link_contract_read_only_without_link_mutation_tool():
    async def discoverer(sources, timeout, trigger):
        return {}

    server = create_mcp_server(None, discoverer)
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "dynamic_executable_profile_execution_link_prerequisites" in names
    for forbidden in (
        "link_dynamic_executable_profile",
        "unlink_dynamic_executable_profile",
        "arm_dynamic_executable_profile",
        "activate_dynamic_executable_profile",
        "execute_dynamic_executable_profile",
    ):
        assert forbidden not in names


def test_execution_link_contract_module_has_no_mutation_or_execution_imports():
    source = Path(app_module.__file__).with_name("dynamic_execution_link_contract.py").read_text()
    for forbidden in (
        "from .control_sessions", "import control_sessions", "_PROFILES[",
        "plan_device_command", "build_safe_control_session", "control_execution",
        "ControlGrantStore", "operator_control", "execute_control_command",
        "persistence", "SQLiteStore",
    ):
        assert forbidden not in source
