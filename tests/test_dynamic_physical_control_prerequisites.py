import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.dynamic_execution_lifecycle import (
    DynamicExecutionLifecycleItem,
    DynamicExecutionLifecycleSet,
)
from iot_discovery.dynamic_physical_control_prerequisites import (
    build_dynamic_physical_control_transition_contracts,
)
from iot_discovery.mcp_api import create_mcp_server


PROFILE_ID = "dynamic-physical-prereq-test"


def lifecycle(stage="linked_quarantined"):
    item = DynamicExecutionLifecycleItem(
        profile_id=PROFILE_ID,
        device_id="switch-physical-prereq-test",
        adapter_id="kasa-local",
        operation="power.set",
        lifecycle_stage=stage,
        runtime_linked=stage == "linked_quarantined",
        ledger_linked=stage == "linked_quarantined",
        reconciliation_healthy=stage == "linked_quarantined",
        next_safe_action="Remain quarantined.",
    )
    return DynamicExecutionLifecycleSet(
        profile_count=1,
        linked_quarantined_count=int(stage == "linked_quarantined"),
        profiles=[item],
    )


def contracts(stage="linked_quarantined", **overrides):
    kwargs = dict(
        physical_control_enabled=False,
        control_scopes_empty=True,
        operator_broker_enabled=False,
        operator_lease_active=False,
        control_credential_configured=False,
        provider_executor_enabled_by_adapter={"kasa-local": False},
    )
    kwargs.update(overrides)
    return build_dynamic_physical_control_transition_contracts(
        lifecycle(stage), **kwargs
    )


def test_linked_quarantined_profile_still_has_no_physical_transition_support():
    result = contracts()
    assert result.contract_count == 1
    assert result.physical_control_transition_supported is False
    assert result.transition_ready_count == 0
    assert result.authority_ready_count == 0
    contract = result.contracts[0]
    items = {item.key: item for item in contract.prerequisites}
    assert contract.linked_quarantined is True
    assert items["transition.explicit_user_authorization"].implemented is False
    assert items["transition.audited_quarantine_release"].implemented is False
    assert items["transition.audited_activation_state"].implemented is False
    assert items["safety.physical_control_disabled"].satisfied is True
    assert items["safety.control_scopes_empty"].satisfied is True
    assert items["safety.operator_broker_disabled"].satisfied is True
    assert items["safety.operator_lease_inactive"].satisfied is True
    assert items["safety.control_credential_unconfigured"].satisfied is True
    assert items["safety.provider_executor_disabled"].satisfied is True
    assert contract.transition_ready is False
    assert contract.armable is False
    assert contract.activation_supported is False
    assert contract.control_authority_granted is False


def test_open_safety_gate_is_reported_as_phase_boundary_violation():
    contract = contracts(physical_control_enabled=True).contracts[0]
    items = {item.key: item for item in contract.prerequisites}
    assert items["safety.physical_control_disabled"].satisfied is False
    assert "violates this phase boundary" in items["safety.physical_control_disabled"].reason
    assert contract.transition_ready is False


def test_profile_must_reach_linked_quarantined_stage():
    contract = contracts(stage="ready_to_link").contracts[0]
    items = {item.key: item for item in contract.prerequisites}
    assert items["profile.linked_quarantined"].satisfied is False
    assert contract.linked_quarantined is False
    assert contract.transition_ready is False

def test_rest_surface_is_get_only(monkeypatch):
    async def current_contracts():
        return contracts()

    monkeypatch.setattr(
        app_module,
        "_current_dynamic_physical_control_transition_prerequisites",
        current_contracts,
    )
    with TestClient(app) as client:
        response = client.get("/dynamic-executable-profile-physical-control-prerequisites")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200
    assert response.json()["authority_ready_count"] == 0
    assert set(schema["paths"]["/dynamic-executable-profile-physical-control-prerequisites"]) == {"get"}
    assert "/operator/dynamic-executable-profile-physical-control-prerequisites" not in schema["paths"]


def test_mcp_exposes_prerequisites_without_transition_mutation_tool():
    async def discoverer(sources, timeout, trigger):
        return {}

    names = {tool.name for tool in asyncio.run(create_mcp_server(None, discoverer).list_tools())}
    assert "dynamic_executable_profile_physical_control_prerequisites" in names
    for forbidden in (
        "authorize_dynamic_executable_profile_physical_control",
        "arm_dynamic_executable_profile",
        "activate_dynamic_executable_profile",
        "release_dynamic_executable_profile_quarantine",
    ):
        assert forbidden not in names


def test_contract_module_has_no_authority_or_execution_imports():
    source = Path(app_module.__file__).with_name("dynamic_physical_control_prerequisites.py").read_text()
    for forbidden in (
        "control_sessions", "control_execution", "operator_control", "ControlGrantStore",
        "link_safe_control_profile", "safe_control_profile", "SQLiteStore", "persistence",
    ):
        assert forbidden not in source