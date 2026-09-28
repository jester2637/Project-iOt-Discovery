import asyncio

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.activation_prerequisites import build_activation_prerequisite_contracts
from iot_discovery.app import app
from iot_discovery.control_profile_proposals import build_reviewed_profile_proposals
from iot_discovery.control_review import build_control_review_queue
from iot_discovery.control_review_decisions import candidate_review_evidence, candidate_review_fingerprint
from iot_discovery.control_target_contracts import build_proposal_target_contracts
from iot_discovery.inactive_profile_readiness import assess_inactive_profile_readiness
from iot_discovery.live_state import LiveStateStore
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.models import DeviceRecord


def fixture():
    device = DeviceRecord(
        id="switch-a", names={"Activation Test Switch"}, model="HS200",
        ip_addresses={"192.168.99.81"}, mac_addresses={"aa:bb:cc:dd:ee:81"},
        capabilities={"kasa.local", "power.switch"},
    )
    state = LiveStateStore()
    live = asyncio.run(state.update(device.id, "kasa-local", {"power.on": False}, stale_after_seconds=600))
    queue = build_control_review_queue([device], {device.id: live})
    candidate = queue.candidates[0]
    decision = {
        "id": 31, "reviewed_at": "2026-09-28T18:00:00+00:00",
        "device_id": device.id, "device_name": device.display_name,
        "adapter_id": candidate.adapter_id, "operation": candidate.operation,
        "decision": "approved", "evidence_fingerprint": candidate_review_fingerprint(candidate),
        "evidence": candidate_review_evidence(candidate), "note": None,
    }
    proposals = build_reviewed_profile_proposals(queue, [decision])
    proposal = proposals.proposals[0]
    contracts = build_proposal_target_contracts(proposals, [device])
    profile = {
        "profile_id": "inactive-activation-test", "proposal_id": proposal.proposal_id,
        "registered_at": "2026-09-28T18:01:00+00:00",
        "review_decision_id": proposal.review_decision_id,
        "evidence_fingerprint": proposal.evidence_fingerprint,
        "device_id": proposal.device_id, "device_name": proposal.device_name,
        "adapter_id": proposal.adapter_id, "operation": proposal.operation,
        "protocol": proposal.protocol, "state_provider_id": proposal.state_provider_id,
        "expected_ip": proposal.expected_ip, "expected_mac": proposal.expected_mac,
        "expected_model": proposal.expected_model,
        "required_capabilities": proposal.required_capabilities,
        "required_state_keys": proposal.required_state_keys,
        "target_parameters": {"on": True},
        "recovery_shape": [item.model_dump(mode="json") for item in proposal.recovery_shape],
        "active": False, "armed": False, "activation_supported": False,
        "control_authority_granted": False,
    }
    readiness = assess_inactive_profile_readiness([profile], proposals, contracts)
    return device, state, decision, profile, readiness


def _by_key(contract):
    return {item.key: item for item in contract.prerequisites}


def test_default_contract_is_descriptive_and_activation_remains_unsupported(monkeypatch):
    for name in (
        "IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED", "IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES",
        "IOT_DISCOVERY_CONTROL_TOKEN", "IOT_DISCOVERY_CONTROL_ENABLED",
        "IOT_DISCOVERY_CONTROL_DEVICES", "IOT_DISCOVERY_CONTROL_ADAPTERS",
        "IOT_DISCOVERY_CONTROL_OPERATIONS", "IOT_DISCOVERY_KASA_WRITE_ENABLED",
        "IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT", "IOT_DISCOVERY_CONTROL_LEASE_TTL_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
    _, _, _, profile, readiness = fixture()
    result = build_activation_prerequisite_contracts([profile], readiness)
    assert result.contract_count == 1 and result.activation_supported is False
    contract = result.contracts[0]
    items = _by_key(contract)
    assert contract.profile_current is True
    assert contract.activation_supported is False and contract.activation_ready is False
    assert contract.control_authority_granted is False and contract.device_mutation_performed is False
    assert items["profile.current"].satisfied is True
    assert items["activation.explicit_approval"].implemented is True
    assert items["activation.executable_profile_promotion"].implemented is False
    assert items["broker.enabled"].satisfied is False
    assert items["control.global_enabled"].satisfied is False
    assert items["executor.implemented"].satisfied is True
    assert items["executor.provider_gate"].satisfied is False
    assert contract.unimplemented_count == 1
    assert contract.all_prerequisites_satisfied is False


def test_even_all_existing_runtime_gates_cannot_make_activation_supported(monkeypatch):
    _, _, _, profile, readiness = fixture()
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES", profile["profile_id"])
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_TOKEN", "configured-control-secret")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", profile["device_id"])
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", profile["adapter_id"])
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", profile["operation"])
    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT", "4102444800")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_TTL_SECONDS", "300")
    contract = build_activation_prerequisite_contracts([profile], readiness).contracts[0]
    items = _by_key(contract)
    for key in (
        "profile.current", "broker.enabled", "broker.profile_scope", "control.token_configured",
        "control.global_enabled", "control.device_scope", "control.adapter_scope",
        "control.operation_scope", "executor.implemented", "executor.provider_gate", "lease.active",
    ):
        assert items[key].satisfied is True, key
    assert items["activation.explicit_approval"].satisfied is False
    assert items["activation.executable_profile_promotion"].satisfied is False
    assert contract.unsatisfied_count == 2
    assert contract.all_prerequisites_satisfied is False
    assert contract.activation_supported is False and contract.activation_ready is False
    assert contract.activation_performed is False and contract.control_authority_granted is False


def test_stale_profile_readiness_is_reflected_as_structural_prerequisite():
    _, _, _, profile, readiness = fixture()
    readiness.profiles[0].current = False
    readiness.profiles[0].blockers = ["drift"]
    contract = build_activation_prerequisite_contracts([profile], readiness).contracts[0]
    assert contract.profile_current is False
    assert _by_key(contract)["profile.current"].satisfied is False
    assert contract.activation_supported is False


def test_rest_and_mcp_prerequisite_contracts_are_read_only(monkeypatch):
    device, state, decision, profile, _ = fixture()
    async def list_devices(): return [device]
    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    monkeypatch.setattr(app_module, "live_state", state)
    monkeypatch.setattr(app_module.STORE, "control_review_decisions", lambda *, latest_only=True, limit=100: [decision])
    monkeypatch.setattr(app_module.STORE, "inactive_control_profiles", lambda *, limit=1000: [profile])
    monkeypatch.setattr(app_module.STORE, "inactive_profile_activation_decisions", lambda *, latest_only=True, limit=1000: [])
    with TestClient(app) as client:
        response = client.get("/inactive-control-profile-activation-prerequisites")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200 and response.json()["contract_count"] == 1
    assert response.json()["activation_supported"] is False
    assert set(schema["paths"]["/inactive-control-profile-activation-prerequisites"]) == {"get"}
    class Registry:
        async def list_devices(self): return [device]
    async def discoverer(sources, timeout, trigger): return {}
    server = create_mcp_server(Registry(), discoverer, state, lambda latest_only, limit: [decision], lambda limit: [profile])
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "inactive_control_profile_activation_prerequisites" in names
    for name in (
        "activate_inactive_control_profile", "approve_inactive_control_profile_activation",
        "promote_inactive_control_profile", "arm_inactive_control_profile", "grant_inactive_control_profile",
    ):
        assert name not in names
