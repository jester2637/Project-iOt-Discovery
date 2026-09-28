import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.executable_profile_registration import build_executable_profile_registration_contracts
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.promotion_proposals import ExecutableProfilePromotionProposal
from iot_discovery.promotion_record_readiness import (
    InertPromotionRecordReadiness,
    InertPromotionRecordReadinessSet,
)
from iot_discovery.promotion_records import build_inert_promotion_record


def promotion_proposal():
    return ExecutableProfilePromotionProposal(
        promotion_proposal_id="promotion-registration-test",
        inactive_profile_id="inactive-registration-test",
        proposal_id="reviewed-registration-test",
        activation_decision_id=31,
        activation_evidence_fingerprint="c" * 64,
        device_id="switch-registration-test",
        device_name="Registration Switch",
        adapter_id="kasa-local",
        operation="power.set",
        protocol="kasa",
        state_provider_id="kasa-local",
        expected_ip="192.168.99.90",
        expected_mac="aa:bb:cc:dd:ee:90",
        expected_model="HS200",
        required_capabilities=["kasa.local", "power.switch"],
        required_state_keys=["power.on"],
        target_parameters={"on": True},
        recovery_shape=[{"operation": "power.set", "parameter_keys": ["on"]}],
    )


def record():
    return build_inert_promotion_record(
        promotion_proposal(), recorded_at="2026-09-28T19:15:00+00:00"
    ).model_dump(mode="json")


def readiness(current=True):
    r = record()
    item = InertPromotionRecordReadiness(
        record_id=r["record_id"],
        promotion_proposal_id=r["promotion_proposal_id"],
        inactive_profile_id=r["inactive_profile_id"],
        device_id=r["device_id"], device_name=r["device_name"],
        adapter_id=r["adapter_id"], operation=r["operation"],
        current=current, structural_match=current,
        blockers=[] if current else ["approval drift"],
    )
    return InertPromotionRecordReadinessSet(
        record_count=1, current_count=int(current), blocked_count=int(not current), records=[item]
    )


def test_current_record_yields_blocked_structural_registration_contract_only():
    result = build_executable_profile_registration_contracts([record()], readiness(True))
    assert result.contract_count == 1
    assert result.registration_ready_count == 0
    assert result.registration_supported is False
    assert result.executable_registry_mutation_supported is False
    contract = result.contracts[0]
    assert contract.record_current is True
    assert contract.registration_contract_id.startswith("registration-")
    assert contract.candidate.candidate_profile_id.startswith("candidate-")
    assert contract.candidate.device_id == "switch-registration-test"
    assert contract.candidate.target_parameters == {"on": True}
    assert contract.candidate.required_state_keys == ["power.on"]
    assert contract.candidate.required_state_values == {}
    assert contract.candidate.runtime_baseline_binding_required is True
    items = {item.key: item for item in contract.prerequisites}
    assert items["promotion_record.current"].satisfied is True
    assert items["registration.explicit_operator_authorization"].implemented is False
    assert items["registration.runtime_baseline_binding"].implemented is False
    assert items["registration.dynamic_registry"].implemented is False
    assert contract.registration_supported is False
    assert contract.registration_ready is False
    assert contract.executable_profile_registered is False
    assert contract.armable is False
    assert contract.activation_supported is False
    assert contract.control_authority_granted is False


def test_stale_record_adds_currentness_blocker_and_never_becomes_ready():
    contract = build_executable_profile_registration_contracts([record()], readiness(False)).contracts[0]
    assert contract.record_current is False
    assert contract.satisfied_count == 0
    assert any("not current" in blocker.lower() for blocker in contract.blockers)
    assert contract.registration_ready is False


def test_registration_contract_ids_are_deterministic():
    first = build_executable_profile_registration_contracts([record()], readiness(True)).contracts[0]
    second = build_executable_profile_registration_contracts([record()], readiness(True)).contracts[0]
    assert first.registration_contract_id == second.registration_contract_id
    assert first.candidate.candidate_profile_id == second.candidate.candidate_profile_id


def test_registration_contract_module_has_no_executable_registry_or_planner_import():
    source = Path(app_module.__file__).with_name("executable_profile_registration.py").read_text()
    for forbidden in ("control_sessions", "_PROFILES", "plan_device_command", "execute_control_command", "ControlGrantStore"):
        assert forbidden not in source


def test_rest_and_mcp_contracts_are_read_only(monkeypatch):
    r = record()

    async def current_readiness():
        return [r], readiness(True)

    monkeypatch.setattr(app_module, "_current_promotion_record_readiness", current_readiness)
    with TestClient(app) as client:
        response = client.get("/inactive-control-profile-executable-registration-contracts")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200
    payload = response.json()
    assert payload["contract_count"] == 1
    assert payload["registration_supported"] is False
    assert set(schema["paths"]["/inactive-control-profile-executable-registration-contracts"]) == {"get"}
    assert "/operator/inactive-control-profile-executable-registration-contracts" not in schema["paths"]

    async def discoverer(sources, timeout, trigger):
        return {}

    server = create_mcp_server(None, discoverer)
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "inactive_control_profile_executable_registration_contracts" in names
    for name in (
        "register_executable_profile", "authorize_executable_profile_registration",
        "activate_candidate_profile", "arm_candidate_profile", "grant_candidate_profile",
    ):
        assert name not in names
