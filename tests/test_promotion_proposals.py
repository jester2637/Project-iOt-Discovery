import asyncio

from fastapi.testclient import TestClient

from iot_discovery.activation_decisions import activation_decision_evidence, activation_decision_fingerprint
from iot_discovery.app import app
from iot_discovery.inactive_profile_readiness import InactiveProfileReadiness, InactiveProfileReadinessSet
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.promotion_proposals import build_executable_profile_promotion_proposals


def profile():
    return {
        "profile_id": "inactive-promotion-test", "proposal_id": "reviewed-promotion-test",
        "review_decision_id": 42, "evidence_fingerprint": "a" * 64,
        "device_id": "switch-promotion", "device_name": "Promotion Switch",
        "adapter_id": "kasa-local", "operation": "power.set", "protocol": "kasa",
        "state_provider_id": "kasa-local", "expected_ip": "192.168.99.88",
        "expected_mac": "aa:bb:cc:dd:ee:88", "expected_model": "HS200",
        "required_capabilities": ["kasa.local", "power.switch"],
        "required_state_keys": ["power.on"], "target_parameters": {"on": True},
        "recovery_shape": [{"operation": "power.set", "parameter_keys": ["on"]}],
        "active": False, "armed": False, "activation_supported": False,
        "control_authority_granted": False,
    }


def readiness(current=True):
    p = profile()
    item = InactiveProfileReadiness(
        profile_id=p["profile_id"], proposal_id=p["proposal_id"], device_id=p["device_id"],
        device_name=p["device_name"], adapter_id=p["adapter_id"], operation=p["operation"],
        current=current, structural_match=current, target_contract_valid=current,
        blockers=[] if current else ["drift"],
    )
    return InactiveProfileReadinessSet(
        profile_count=1, current_count=int(current), blocked_count=int(not current), profiles=[item]
    )


def approved_decision():
    p = profile()
    return {
        "id": 9, "profile_id": p["profile_id"], "proposal_id": p["proposal_id"],
        "decision": "approved", "evidence_fingerprint": activation_decision_fingerprint(p),
        "evidence": activation_decision_evidence(p), "note": "approved",
    }


def test_current_approved_profile_yields_structural_promotion_preview_only():
    p = profile()
    result = build_executable_profile_promotion_proposals([p], readiness(True), [approved_decision()])
    assert result.proposal_count == 1
    proposal = result.proposals[0]
    assert proposal.inactive_profile_id == p["profile_id"]
    assert proposal.activation_decision_id == 9
    assert proposal.target_parameters == {"on": True}
    assert proposal.promotion_proposal_id.startswith("promotion-")
    assert proposal.structural_preview_only is True
    assert proposal.executable_profile_registered is False
    assert proposal.promotion_supported is False
    assert proposal.promotion_performed is False
    assert proposal.activation_supported is False
    assert proposal.activation_performed is False
    assert proposal.control_authority_granted is False
    assert proposal.device_mutation_performed is False


def test_preview_fails_closed_for_missing_rejected_stale_or_noncurrent_approval():
    p = profile()
    approved = approved_decision()
    cases = [
        [],
        [{**approved, "id": 10, "decision": "rejected"}],
        [{**approved, "id": 11, "evidence_fingerprint": "0" * 64}],
    ]
    for decisions in cases:
        assert build_executable_profile_promotion_proposals([p], readiness(True), decisions).proposal_count == 0
    assert build_executable_profile_promotion_proposals([p], readiness(False), [approved]).proposal_count == 0


def test_promotion_proposal_id_is_deterministic_and_bound_to_decision():
    p = profile(); d = approved_decision()
    first = build_executable_profile_promotion_proposals([p], readiness(True), [d]).proposals[0]
    second = build_executable_profile_promotion_proposals([p], readiness(True), [d]).proposals[0]
    assert first.promotion_proposal_id == second.promotion_proposal_id
    newer = {**d, "id": d["id"] + 1}
    third = build_executable_profile_promotion_proposals([p], readiness(True), [newer]).proposals[0]
    assert first.promotion_proposal_id != third.promotion_proposal_id


def test_rest_and_mcp_expose_preview_only_no_promotion_mutation_tool():
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()
    assert set(schema["paths"]["/inactive-control-profile-promotion-proposals"]) == {"get"}
    paths = set(schema["paths"])
    assert "/operator/inactive-control-profile-promotion-proposals" not in paths
    assert "/operator/inactive-control-profiles/{profile_id}/promote" not in paths

    async def discoverer(sources, timeout, trigger): return {}
    server = create_mcp_server(None, discoverer)
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "inactive_control_profile_promotion_proposals" in names
    for name in (
        "promote_inactive_control_profile", "register_executable_profile",
        "activate_inactive_control_profile", "arm_inactive_control_profile",
        "grant_inactive_control_profile",
    ):
        assert name not in names
