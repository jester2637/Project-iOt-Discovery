import asyncio

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.control_profile_proposals import ReviewedProfileProposalSet, build_reviewed_profile_proposals
from iot_discovery.control_review import build_control_review_queue
from iot_discovery.control_review_decisions import candidate_review_evidence, candidate_review_fingerprint
from iot_discovery.control_target_contracts import build_proposal_target_contracts
from iot_discovery.inactive_profile_readiness import assess_inactive_profile_readiness
from iot_discovery.live_state import LiveStateStore
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.models import DeviceRecord


def fixture():
    device = DeviceRecord(
        id="switch-r", names={"Ready Switch"}, model="HS200",
        ip_addresses={"192.168.99.80"}, mac_addresses={"aa:bb:cc:dd:ee:80"},
        capabilities={"kasa.local", "power.switch"},
    )
    state = LiveStateStore()
    live = asyncio.run(state.update(device.id, "kasa-local", {"power.on": False}, stale_after_seconds=600))
    queue = build_control_review_queue([device], {device.id: live})
    candidate = queue.candidates[0]
    decision = {
        "id": 21, "reviewed_at": "2026-09-28T17:00:00+00:00",
        "device_id": device.id, "device_name": device.display_name,
        "adapter_id": candidate.adapter_id, "operation": candidate.operation,
        "decision": "approved", "evidence_fingerprint": candidate_review_fingerprint(candidate),
        "evidence": candidate_review_evidence(candidate), "note": None,
    }
    proposals = build_reviewed_profile_proposals(queue, [decision])
    proposal = proposals.proposals[0]
    contracts = build_proposal_target_contracts(proposals, [device])
    profile = {
        "profile_id": "inactive-ready", "proposal_id": proposal.proposal_id,
        "registered_at": "2026-09-28T17:01:00+00:00",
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
    return device, state, decision, proposals, contracts, profile


def test_current_inactive_profile_is_assessment_current_but_never_activatable():
    _, _, _, proposals, contracts, profile = fixture()
    result = assess_inactive_profile_readiness([profile], proposals, contracts)
    assert result.profile_count == 1 and result.current_count == 1 and result.blocked_count == 0
    item = result.profiles[0]
    assert item.current is True and item.structural_match is True and item.target_contract_valid is True
    assert item.activation_supported is False and item.activation_performed is False
    assert item.control_authority_granted is False and item.device_mutation_performed is False


def test_missing_current_proposal_blocks_inactive_profile():
    _, _, _, _, contracts, profile = fixture()
    result = assess_inactive_profile_readiness([profile], ReviewedProfileProposalSet(), contracts)
    item = result.profiles[0]
    assert item.current is False and item.structural_match is False and item.target_contract_valid is False
    assert "no longer current" in item.blockers[0]


def test_structural_and_target_drift_fail_closed():
    _, _, _, proposals, contracts, profile = fixture()
    drifted = {**profile, "evidence_fingerprint": "0" * 64, "target_parameters": {"on": 1}}
    item = assess_inactive_profile_readiness([drifted], proposals, contracts).profiles[0]
    assert item.current is False and item.structural_match is False and item.target_contract_valid is False
    assert any("structural binding changed" in blocker for blocker in item.blockers)
    assert any("must be a boolean" in blocker for blocker in item.blockers)


def test_rest_and_mcp_readiness_are_read_only(monkeypatch):
    device, state, decision, _, _, profile = fixture()
    async def list_devices(): return [device]
    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    monkeypatch.setattr(app_module, "live_state", state)
    monkeypatch.setattr(app_module.STORE, "control_review_decisions", lambda *, latest_only=True, limit=100: [decision])
    monkeypatch.setattr(app_module.STORE, "inactive_control_profiles", lambda *, limit=1000: [profile])
    with TestClient(app) as client:
        response = client.get("/inactive-control-profile-readiness")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200 and response.json()["current_count"] == 1
    assert set(schema["paths"]["/inactive-control-profile-readiness"]) == {"get"}
    class Registry:
        async def list_devices(self): return [device]
    async def discoverer(sources, timeout, trigger): return {}
    server = create_mcp_server(Registry(), discoverer, state, lambda latest_only, limit: [decision], lambda limit: [profile])
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "inactive_control_profile_readiness" in names
    for name in ("activate_inactive_control_profile", "arm_inactive_control_profile", "grant_inactive_control_profile"):
        assert name not in names
