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
from iot_discovery.live_state import DeviceLiveState, LiveStateStore
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.models import DeviceRecord
from iot_discovery.registry import DeviceRegistry


def switch(device_id: str = "switch-1") -> DeviceRecord:
    return DeviceRecord(
        id=device_id,
        names={"Test Switch"},
        model="HS200",
        ip_addresses={"192.168.99.50"},
        mac_addresses={"aa:bb:cc:dd:ee:ff"},
        capabilities={"kasa.local", "power.switch"},
    )


def queue_for(device: DeviceRecord, value: bool):
    state = LiveStateStore()
    live = asyncio.run(state.update(
        device.id,
        "kasa-local",
        {"power.on": value},
        stale_after_seconds=600,
    ))
    return build_control_review_queue([device], {device.id: live}), state


def approval_record(candidate, decision: str = "approved") -> dict[str, object]:
    return {
        "id": 7,
        "reviewed_at": "2026-09-28T15:00:00+00:00",
        "device_id": candidate.device_id,
        "device_name": candidate.device_name,
        "adapter_id": candidate.adapter_id,
        "operation": candidate.operation,
        "decision": decision,
        "evidence_fingerprint": candidate_review_fingerprint(candidate),
        "evidence": candidate_review_evidence(candidate),
        "note": "structural review complete",
        "profile_registered": False,
        "control_authority_granted": False,
    }


def test_current_approval_yields_structural_proposal_without_target_values():
    device = switch()
    queue, _ = queue_for(device, False)
    candidate = queue.candidates[0]
    result = build_reviewed_profile_proposals(queue, [approval_record(candidate)])
    assert result.proposal_count == 1
    proposal = result.proposals[0]
    assert proposal.device_id == device.id
    assert proposal.adapter_id == "kasa-local"
    assert proposal.operation == "power.set"
    assert proposal.state_provider_id == "kasa-local"
    assert proposal.state_key == "power.on"
    assert proposal.required_state_keys == ["power.on"]
    assert proposal.target_parameter_keys == ["on"]
    assert [item.model_dump() for item in proposal.recovery_shape] == [
        {"operation": "power.set", "parameter_keys": ["on"]}
    ]
    payload = proposal.model_dump(mode="json")
    assert "target_parameters" not in payload
    assert "current_value" not in payload
    assert proposal.structural_preview_only is True
    assert proposal.target_parameters_selected is False
    assert proposal.profile_registered is False
    assert proposal.registration_ready is False
    assert proposal.automatic_registration_allowed is False
    assert proposal.control_authority_granted is False


def test_proposal_id_is_stable_across_transient_state_value_changes():
    device = switch()
    off_queue, _ = queue_for(device, False)
    on_queue, _ = queue_for(device, True)
    off_candidate = off_queue.candidates[0]
    record = approval_record(off_candidate)
    off = build_reviewed_profile_proposals(off_queue, [record]).proposals[0]
    on = build_reviewed_profile_proposals(on_queue, [record]).proposals[0]
    assert candidate_review_fingerprint(off_candidate) == candidate_review_fingerprint(
        on_queue.candidates[0]
    )
    assert off.proposal_id == on.proposal_id
    assert off.evidence_fingerprint == on.evidence_fingerprint


def test_rejected_stale_and_blocked_reviews_do_not_yield_proposals():
    device = switch()
    queue, _ = queue_for(device, False)
    candidate = queue.candidates[0]
    rejected = build_reviewed_profile_proposals(
        queue, [approval_record(candidate, decision="rejected")]
    )
    assert rejected.proposal_count == 0

    changed = device.model_copy(deep=True)
    changed.model = "HS200-v2"
    changed_queue, _ = queue_for(changed, False)
    stale = build_reviewed_profile_proposals(
        changed_queue, [approval_record(candidate)]
    )
    assert stale.proposal_count == 0

    blocked_queue = build_control_review_queue(
        [device], {device.id: DeviceLiveState(device_id=device.id)}
    )
    blocked_record = approval_record(blocked_queue.candidates[0])
    blocked = build_reviewed_profile_proposals(blocked_queue, [blocked_record])
    assert blocked.proposal_count == 0


def test_dimmer_proposal_preserves_companion_recovery_shape():
    device = DeviceRecord(
        id="dimmer-1", names={"Dimmer"}, model="KS230",
        ip_addresses={"192.168.99.70"}, mac_addresses={"01:23:45:67:89:ab"},
        capabilities={"kasa.local", "kasa.dimmer", "power.switch"},
    )
    state = LiveStateStore()
    live = asyncio.run(state.update(
        device.id, "kasa-local",
        {"light.brightness": 34, "power.on": False},
        stale_after_seconds=600,
    ))
    queue = build_control_review_queue([device], {device.id: live})
    candidate = next(
        item for item in queue.candidates
        if item.operation == "light.set_brightness"
    )
    proposal = build_reviewed_profile_proposals(
        queue, [approval_record(candidate)]
    ).proposals[0]
    assert proposal.target_parameter_keys == ["brightness"]
    assert proposal.required_state_keys == ["light.brightness", "power.on"]
    assert [item.model_dump() for item in proposal.recovery_shape] == [
        {"operation": "light.set_brightness", "parameter_keys": ["brightness"]},
        {"operation": "power.set", "parameter_keys": ["on"]},
    ]


def test_rest_profile_proposals_is_read_only(monkeypatch):
    device = switch()
    queue, state = queue_for(device, False)
    candidate = queue.candidates[0]
    records = [approval_record(candidate)]

    async def list_devices():
        return [device]

    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    monkeypatch.setattr(app_module, "live_state", state)
    monkeypatch.setattr(
        app_module.STORE,
        "control_review_decisions",
        lambda *, latest_only=True, limit=100: records[:limit],
    )

    with TestClient(app) as client:
        response = client.get("/control-profile-proposals")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200
    payload = response.json()
    assert payload["proposal_count"] == 1
    assert payload["structural_preview_only"] is True
    assert payload["profile_creation_performed"] is False
    assert payload["automatic_profile_creation_allowed"] is False
    assert payload["control_authority_granted"] is False
    assert set(schema["paths"]["/control-profile-proposals"]) == {"get"}


async def _discoverer(sources, timeout, trigger):
    return {}


def test_mcp_exposes_proposal_preview_but_no_registration_tool():
    device = switch()
    queue, state = queue_for(device, False)
    record = approval_record(queue.candidates[0])

    class Registry:
        async def list_devices(self):
            return [device]

    server = create_mcp_server(
        Registry(),
        _discoverer,
        state,
        lambda latest_only, limit: [record][:limit],
    )
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "control_profile_proposals" in names
    for name in (
        "create_control_profile",
        "register_control_profile",
        "activate_control_profile",
        "arm_control_profile",
        "grant_control_authority",
    ):
        assert name not in names
