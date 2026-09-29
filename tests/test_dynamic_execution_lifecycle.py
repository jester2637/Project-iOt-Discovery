import asyncio

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.control_sessions import SafeControlProfile
from iot_discovery.dynamic_executable_profiles import DynamicExecutableProfileRecord
from iot_discovery.dynamic_execution_lifecycle import (
    DynamicExecutionLifecycleSet, build_dynamic_execution_lifecycle,
)
from iot_discovery.dynamic_execution_link_contract import (
    DynamicExecutionLinkContract, DynamicExecutionLinkContractSet,
)
from iot_discovery.dynamic_link_reconciliation import (
    DynamicLinkReconciliationItem, DynamicLinkReconciliationSet,
)
from iot_discovery.dynamic_profile_readiness import (
    DynamicExecutableProfileReadiness, DynamicExecutableProfileReadinessSet,
)
from iot_discovery.mcp_api import create_mcp_server


PROFILE_ID = "dynamic-lifecycle-test"


def record():
    profile = SafeControlProfile(        profile_id=PROFILE_ID,
        display_name="Lifecycle test",
        device_id="switch-lifecycle-test",
        adapter_id="kasa-local",
        operation="power.set",
        state_provider_id="kasa-local",
        target_parameters={"on": False},
        required_state={"power.on": True},
    )
    return DynamicExecutableProfileRecord(
        profile_id=PROFILE_ID,
        registration_contract_id="registration-lifecycle-test",
        promotion_record_id="promotion-lifecycle-test",
        candidate_profile_id="candidate-lifecycle-test",
        registered_at="2026-09-29T12:00:00+00:00",
        activation_decision_id=1,
        activation_evidence_fingerprint="a" * 64,
        profile=profile,
    ).model_dump(mode="json")


def readiness(*, current=True):
    item = DynamicExecutableProfileReadiness(
        profile_id=PROFILE_ID,
        registration_contract_id="registration-lifecycle-test",
        promotion_record_id="promotion-lifecycle-test",
        candidate_profile_id="candidate-lifecycle-test",        device_id="switch-lifecycle-test",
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


def contracts(*, ready=False, blockers=None):
    item = DynamicExecutionLinkContract(
        profile_id=PROFILE_ID,
        device_id="switch-lifecycle-test",
        adapter_id="kasa-local",
        operation="power.set",
        dynamic_profile_current=True,
        blockers=list(blockers or []),        execution_link_supported=True,
        execution_link_ready=ready,
    )
    return DynamicExecutionLinkContractSet(
        contract_count=1,
        contracts=[item],
        execution_link_supported=True,
        execution_link_ready_count=int(ready),
    )


def reconciliation(*, runtime=False, ledger=False, unhealthy=False):
    if not (runtime or ledger):
        return DynamicLinkReconciliationSet()
    item = DynamicLinkReconciliationItem(
        profile_id=PROFILE_ID,
        runtime_linked=runtime,
        ledger_linked=ledger,
        readiness_present=True,
        dynamic_profile_current=True,
        safety_closed=not unhealthy,
        should_revoke_runtime=bool(unhealthy and runtime),
        should_close_ledger=bool(unhealthy and ledger),
        reasons=["link drift"] if unhealthy else [],
    )
    return DynamicLinkReconciliationSet(
        linked_runtime_count=int(runtime),
        linked_ledger_count=int(ledger),
        healthy_count=int(runtime and ledger and not unhealthy),        revoke_runtime_count=int(unhealthy and runtime),
        close_ledger_count=int(unhealthy and ledger),
        items=[item],
    )


def lifecycle(*, current=True, ready=False, runtime=False, ledger=False, unhealthy=False):
    return build_dynamic_execution_lifecycle(
        [record()],
        readiness(current=current),
        contracts(ready=ready, blockers=[] if ready else ["link authorization required"]),
        reconciliation(runtime=runtime, ledger=ledger, unhealthy=unhealthy),
    )


def test_stale_profile_reports_registered_stale_without_authority():
    result = lifecycle(current=False)
    item = result.profiles[0]
    assert item.lifecycle_stage == "registered_stale"
    assert result.registered_stale_count == 1
    assert item.physical_control_transition_supported is False
    assert item.control_authority_granted is False
    assert result.authority_ready_count == 0


def test_current_link_ready_profile_reports_ready_to_link():
    result = lifecycle(current=True, ready=True)
    item = result.profiles[0]
    assert item.lifecycle_stage == "ready_to_link"
    assert result.ready_to_link_count == 1
    assert item.execution_link_ready is True
    assert item.armable is False
    assert item.control_authority_granted is False


def test_linked_healthy_profile_is_quarantined_not_authorized():
    result = lifecycle(current=True, runtime=True, ledger=True)
    item = result.profiles[0]
    assert item.lifecycle_stage == "linked_quarantined"
    assert result.linked_quarantined_count == 1
    assert item.reconciliation_healthy is True
    assert item.runtime_linked is True
    assert item.ledger_linked is True
    assert item.physical_control_transition_supported is False
    assert "grants no physical-control authority" in " ".join(item.remaining_authority_blockers)
    assert item.activation_supported is False
    assert item.control_authority_granted is False


def test_inconsistent_link_reports_fail_closed_stage():
    result = lifecycle(current=True, runtime=True, ledger=True, unhealthy=True)
    item = result.profiles[0]
    assert item.lifecycle_stage == "link_inconsistent"
    assert result.link_inconsistent_count == 1
    assert item.reconciliation_healthy is False
    assert "fail-closed reconciliation" in item.next_safe_action.lower()


def test_current_profile_with_blockers_reports_registered_current():
    result = lifecycle(current=True, ready=False)
    item = result.profiles[0]
    assert item.lifecycle_stage == "registered_current"
    assert item.execution_link_ready is False
    assert "link authorization required" in item.link_blockers


def test_rest_lifecycle_surface_is_get_only(monkeypatch):
    async def current_lifecycle():
        return lifecycle(current=True, ready=True)

    monkeypatch.setattr(app_module, "_current_dynamic_execution_lifecycle", current_lifecycle)
    with TestClient(app) as client:
        response = client.get("/dynamic-executable-profile-execution-lifecycle")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200
    assert response.json()["ready_to_link_count"] == 1
    assert set(schema["paths"]["/dynamic-executable-profile-execution-lifecycle"]) == {"get"}
    assert "/operator/dynamic-executable-profile-execution-lifecycle" not in schema["paths"]


def test_mcp_exposes_lifecycle_status_read_only():
    async def discoverer(sources, timeout, trigger):
        return {}

    server = create_mcp_server(None, discoverer)
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "dynamic_executable_profile_execution_lifecycle" in names
    for forbidden in (
        "arm_dynamic_executable_profile",
        "activate_dynamic_executable_profile",
        "authorize_dynamic_executable_profile",
        "transition_dynamic_executable_profile_to_control",
    ):
        assert forbidden not in names
