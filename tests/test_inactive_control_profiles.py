import asyncio
import sqlite3

import pytest
from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.control_profile_proposals import build_reviewed_profile_proposals
from iot_discovery.control_review import build_control_review_queue
from iot_discovery.control_review_decisions import candidate_review_evidence, candidate_review_fingerprint
from iot_discovery.control_target_contracts import build_proposal_target_contracts
from iot_discovery.inactive_control_profiles import inactive_profile_id, validate_inactive_profile_registration
from iot_discovery.live_state import LiveStateStore
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.models import DeviceRecord
from iot_discovery.operator_sessions import OperatorSessionStatus
from iot_discovery.persistence import SCHEMA_VERSION, SQLiteStore


def switch():
    return DeviceRecord(
        id="switch-1", names={"Test Switch"}, model="HS200",
        ip_addresses={"192.168.99.50"}, mac_addresses={"aa:bb:cc:dd:ee:ff"},
        capabilities={"kasa.local", "power.switch"},
    )


def proposal_fixture():
    device = switch()
    state = LiveStateStore()
    live = asyncio.run(state.update(device.id, "kasa-local", {"power.on": False}, stale_after_seconds=600))
    queue = build_control_review_queue([device], {device.id: live})
    candidate = queue.candidates[0]
    decision = {
        "id": 11, "reviewed_at": "2026-09-28T15:00:00+00:00",
        "device_id": device.id, "device_name": device.display_name,
        "adapter_id": candidate.adapter_id, "operation": candidate.operation,
        "decision": "approved", "evidence_fingerprint": candidate_review_fingerprint(candidate),
        "evidence": candidate_review_evidence(candidate), "note": "approved",
    }
    proposal_set = build_reviewed_profile_proposals(queue, [decision])
    proposal = proposal_set.proposals[0]
    contract = build_proposal_target_contracts(proposal_set, [device]).contracts[0]
    return device, state, decision, proposal, contract


def authenticated_operator(*args, **kwargs):
    return OperatorSessionStatus(authenticated=True, expires_at="2099-01-01T00:00:00Z", csrf_required=True, reason="ok")


def test_registration_validation_uses_target_contract_without_planning():
    _, _, _, proposal, contract = proposal_fixture()
    assert validate_inactive_profile_registration(proposal, contract, {"on": True}) == {"on": True}
    with pytest.raises(ValueError, match="Unknown target parameter"):
        validate_inactive_profile_registration(proposal, contract, {"on": True, "extra": 1})
    with pytest.raises(ValueError, match="must be a boolean"):
        validate_inactive_profile_registration(proposal, contract, {"on": "yes"})
    first = inactive_profile_id(proposal, {"on": True})
    assert first == inactive_profile_id(proposal, {"on": True})
    assert first != inactive_profile_id(proposal, {"on": False})


def test_schema_v8_persists_inactive_profile_without_activation_surface(tmp_path):
    store = SQLiteStore(tmp_path / "iot.db")
    profile = {
        "profile_id": "inactive-test", "proposal_id": "reviewed-test",
        "registered_at": "2026-09-28T16:00:00+00:00", "review_decision_id": 11,
        "evidence_fingerprint": "a" * 64, "device_id": "switch-1", "device_name": "Test Switch",
        "adapter_id": "kasa-local", "operation": "power.set", "protocol": "kasa",
        "state_provider_id": "kasa-local", "expected_ip": "192.168.99.50",
        "expected_mac": "aa:bb:cc:dd:ee:ff", "expected_model": "HS200",
        "required_capabilities": ["kasa.local", "power.switch"], "required_state_keys": ["power.on"],
        "target_parameters": {"on": True}, "recovery_shape": [{"operation": "power.set", "parameter_keys": ["on"]}],
        "active": False, "armed": False, "activation_supported": False, "control_authority_granted": False,
    }
    store.save_inactive_control_profile(profile)
    assert store.inactive_control_profiles() == [profile]
    with pytest.raises(sqlite3.IntegrityError):
        store.save_inactive_control_profile({**profile, "profile_id": "inactive-other"})
    with sqlite3.connect(store.path) as connection:
        version = int(connection.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0])
    assert version == SCHEMA_VERSION == 10


def test_operator_registration_requires_current_approved_proposal_and_stays_inactive(monkeypatch):
    device, state, decision, proposal, _ = proposal_fixture()
    async def list_devices(): return [device]
    records = []
    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    monkeypatch.setattr(app_module, "live_state", state)
    monkeypatch.setattr(app_module.STORE, "control_review_decisions", lambda *, latest_only=True, limit=100: [decision])
    monkeypatch.setattr(app_module.STORE, "inactive_control_profiles", lambda *, limit=1000: list(records))
    monkeypatch.setattr(app_module.STORE, "save_inactive_control_profile", lambda profile: records.append(dict(profile)))
    body = {"proposal_id": proposal.proposal_id, "target_parameters": {"on": True}}
    with TestClient(app, base_url="https://iot.test") as client:
        blocked = client.post("/operator/inactive-control-profiles", json=body)
    assert blocked.status_code == 403
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        response = client.post("/operator/inactive-control-profiles", headers={"X-IOT-Operator-CSRF": "csrf"}, json=body)
        listing = client.get("/inactive-control-profiles")
        duplicate = client.post("/operator/inactive-control-profiles", headers={"X-IOT-Operator-CSRF": "csrf"}, json=body)
    assert response.status_code == 200
    saved = response.json()["profile"]
    assert saved["active"] is False and saved["armed"] is False
    assert saved["activation_supported"] is False and saved["control_authority_granted"] is False
    assert listing.json()["count"] == 1 and listing.json()["all_inactive"] is True
    assert duplicate.status_code == 409


def test_rest_and_mcp_expose_no_inactive_profile_activation_tools(monkeypatch):
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()
    assert set(schema["paths"]["/inactive-control-profiles"]) == {"get"}
    paths = set(schema["paths"])
    assert "/operator/inactive-control-profiles/{profile_id}/activate" not in paths
    async def discoverer(sources, timeout, trigger): return {}
    server = create_mcp_server(None, discoverer, inactive_profile_loader=lambda limit: [])
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "inactive_control_profiles" in names
    for name in ("activate_inactive_control_profile", "arm_inactive_control_profile", "grant_inactive_control_profile"):
        assert name not in names
