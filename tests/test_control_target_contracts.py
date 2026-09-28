import asyncio

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.control_profile_proposals import build_reviewed_profile_proposals
from iot_discovery.control_review import build_control_review_queue
from iot_discovery.control_review_decisions import (
    candidate_review_evidence,
    candidate_review_fingerprint,
)
from iot_discovery.control_target_contracts import build_proposal_target_contracts
from iot_discovery.live_state import LiveStateStore
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.models import DeviceRecord


def device_and_proposal():
    device = DeviceRecord(
        id="switch-1", names={"Test Switch"}, model="HS200",
        ip_addresses={"192.168.99.50"}, mac_addresses={"aa:bb:cc:dd:ee:ff"},
        capabilities={"kasa.local", "power.switch"},
    )
    state = LiveStateStore()
    live = asyncio.run(state.update(
        device.id, "kasa-local", {"power.on": False}, stale_after_seconds=600
    ))
    queue = build_control_review_queue([device], {device.id: live})
    candidate = queue.candidates[0]
    record = {
        "id": 7, "reviewed_at": "2026-09-28T15:00:00+00:00",
        "device_id": candidate.device_id, "device_name": candidate.device_name,
        "adapter_id": candidate.adapter_id, "operation": candidate.operation,
        "decision": "approved", "evidence_fingerprint": candidate_review_fingerprint(candidate),
        "evidence": candidate_review_evidence(candidate), "note": None,
    }
    proposals = build_reviewed_profile_proposals(queue, [record])
    return device, state, record, proposals


def test_power_proposal_contract_derives_boolean_parameter():
    device, _, none, proposals = device_and_proposal()
    result = build_proposal_target_contracts(proposals, [device])
    assert result.contract_count == 1
    assert result.validation_ready_count == 1
    contract = result.contracts[0]
    assert contract.exact_parameter_keys == ["on"]
    assert contract.parameters[0].model_dump() == {
        "name": "on", "value_type": "boolean", "required": True,
        "minimum": None, "maximum": None, "step": None,
    }
    assert contract.target_selection_performed is False
    assert contract.target_persisted is False
    assert contract.profile_registered is False
    assert contract.control_authority_granted is False


def test_brightness_contract_inherits_catalog_range():
    device = DeviceRecord(
        id="dimmer-1", names={"Dimmer"}, model="KS230",
        ip_addresses={"192.168.99.70"}, mac_addresses={"01:23:45:67:89:ab"},
        capabilities={"kasa.local", "kasa.dimmer", "power.switch"},
    )
    state = LiveStateStore()
    live = asyncio.run(state.update(
        device.id, "kasa-local", {"light.brightness": 34, "power.on": False},
        stale_after_seconds=600,
    ))
    queue = build_control_review_queue([device], {device.id: live})
    candidate = next(i for i in queue.candidates if i.operation == "light.set_brightness")
    record = {
        "id": 8, "reviewed_at": "2026-09-28T15:00:00+00:00",
        "device_id": candidate.device_id, "device_name": candidate.device_name,
        "adapter_id": candidate.adapter_id, "operation": candidate.operation,
        "decision": "approved", "evidence_fingerprint": candidate_review_fingerprint(candidate),
        "evidence": candidate_review_evidence(candidate), "note": None,
    }
    proposals = build_reviewed_profile_proposals(queue, [record])
    contract = build_proposal_target_contracts(proposals, [device]).contracts[0]
    param = contract.parameters[0]
    assert (param.name, param.value_type, param.minimum, param.maximum, param.step) == (
        "brightness", "integer", 0, 100, 1
    )


def test_contract_fails_closed_on_proposal_catalog_shape_drift():
    device, _, none, proposals = device_and_proposal()
    proposals.proposals[0].target_parameter_keys = ["wrong_key"]
    contract = build_proposal_target_contracts(proposals, [device]).contracts[0]
    assert contract.validation_ready is False
    assert "Target parameter shape" in contract.blockers[0]

def test_rest_target_contracts_are_read_only(monkeypatch):
    device, state, record, _ = device_and_proposal()
    async def list_devices(): return [device]
    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    monkeypatch.setattr(app_module, "live_state", state)
    monkeypatch.setattr(app_module.STORE, "control_review_decisions", lambda *, latest_only=True, limit=100: [record][:limit])
    with TestClient(app) as client:
        response = client.get("/control-profile-target-contracts")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200
    payload = response.json()
    assert payload["contract_count"] == 1
    assert payload["read_only_contracts"] is True
    assert payload["target_selection_performed"] is False
    assert payload.get("target_persistence_performed", False) is False
    assert payload["profile_creation_performed"] is False
    assert payload["control_authority_granted"] is False
    assert set(schema["paths"]["/control-profile-target-contracts"]) == {"get"}


async def _discoverer(sources, timeout, trigger):
    return {}


def test_mcp_target_contracts_remain_read_only():
    device, state, record, _ = device_and_proposal()
    class Registry:
        async def list_devices(self): return [device]

    server = create_mcp_server(Registry(), _discoverer, state, lambda latest_only, limit: [record][:limit])
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "control_profile_target_contracts" in names
    for name in ("select_proposal_target", "persist_proposal_target", "register_control_profile", "grant_control_authority"):
        assert name not in names
