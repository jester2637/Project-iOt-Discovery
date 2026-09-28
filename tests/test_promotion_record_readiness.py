import asyncio

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.promotion_proposals import (
    ExecutableProfilePromotionProposal,
    ExecutableProfilePromotionProposalSet,
)
from iot_discovery.promotion_record_readiness import assess_inert_promotion_record_readiness
from iot_discovery.promotion_records import build_inert_promotion_record


def proposal():
    return ExecutableProfilePromotionProposal(
        promotion_proposal_id="promotion-readiness-test",
        inactive_profile_id="inactive-readiness-test",
        proposal_id="reviewed-readiness-test",
        activation_decision_id=27,
        activation_evidence_fingerprint="b" * 64,
        device_id="switch-readiness-test",
        device_name="Readiness Switch",
        adapter_id="kasa-local",
        operation="power.set",
        protocol="kasa",
        state_provider_id="kasa-local",
        expected_ip="192.168.99.89",
        expected_mac="aa:bb:cc:dd:ee:89",
        expected_model="HS200",
        required_capabilities=["kasa.local", "power.switch"],
        required_state_keys=["power.on"],
        target_parameters={"on": True},
        recovery_shape=[{"operation": "power.set", "parameter_keys": ["on"]}],
    )


def proposal_set():
    p = proposal()
    return ExecutableProfilePromotionProposalSet(proposal_count=1, proposals=[p])


def record():
    return build_inert_promotion_record(
        proposal(), recorded_at="2026-09-28T19:00:00+00:00"
    ).model_dump(mode="json")


def test_exact_inert_promotion_record_is_current_but_never_executable():
    result = assess_inert_promotion_record_readiness([record()], proposal_set())
    assert result.record_count == 1
    assert result.current_count == 1
    assert result.blocked_count == 0
    item = result.records[0]
    assert item.current is True
    assert item.structural_match is True
    assert item.blockers == []
    assert item.executable_profile_registered is False
    assert item.executable_registry_linked is False
    assert item.promotion_supported is False
    assert item.activation_supported is False
    assert item.control_authority_granted is False


def test_missing_or_drifted_promotion_record_fails_closed():
    missing = assess_inert_promotion_record_readiness(
        [record()], ExecutableProfilePromotionProposalSet()
    ).records[0]
    assert missing.current is False
    assert "no longer current" in missing.blockers[0]

    drifted = {**record(), "target_parameters": {"on": False}}
    drift = assess_inert_promotion_record_readiness([drifted], proposal_set()).records[0]
    assert drift.current is False
    assert drift.structural_match is False
    assert "target_parameters" in drift.blockers[0]


def test_rest_readiness_endpoint_is_read_only_and_fail_closed(monkeypatch):
    async def current_proposals():
        return proposal_set()

    monkeypatch.setattr(app_module, "_current_promotion_proposals", current_proposals)
    monkeypatch.setattr(app_module.STORE, "inert_promotion_records", lambda *, limit=1000: [record()])
    with TestClient(app) as client:
        response = client.get("/inactive-control-profile-promotion-record-readiness")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200
    payload = response.json()
    assert payload["current_count"] == 1
    assert payload["executable_profile_registration_supported"] is False
    assert payload["promotion_supported"] is False
    assert set(schema["paths"]["/inactive-control-profile-promotion-record-readiness"]) == {"get"}
    assert "/operator/inactive-control-profile-promotion-record-readiness" not in schema["paths"]


def test_mcp_exposes_readiness_but_no_promotion_record_activation_tools():
    async def discoverer(sources, timeout, trigger):
        return {}

    server = create_mcp_server(None, discoverer)
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "inactive_control_profile_promotion_record_readiness" in names
    for name in (
        "promote_promotion_record", "register_executable_profile",
        "activate_promotion_record", "arm_promotion_record", "grant_promotion_record",
    ):
        assert name not in names
