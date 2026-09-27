import asyncio

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.control_review import build_control_review_queue
from iot_discovery.live_state import LiveStateStore
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.models import DeviceRecord
from iot_discovery.registry import DeviceRegistry


def fresh_state(device_id, source, values):
    store = LiveStateStore()
    return asyncio.run(store.update(
        device_id, source, values, stale_after_seconds=600,
    ))


def kasa_switch(device_id="switch-1"):
    return DeviceRecord(
        id=device_id, names={"Test Switch"}, model="HS200",
        ip_addresses={"192.168.99.50"}, mac_addresses={"aa:bb:cc:dd:ee:ff"},
        capabilities={"kasa.local", "power.switch"},
    )


def test_unreviewed_reversible_kasa_power_is_ready_for_review():
    device = kasa_switch()
    live = fresh_state(device.id, "kasa-local", {"power.on": False})
    queue = build_control_review_queue([device], {device.id: live})
    assert queue.candidate_count == 1
    assert queue.ready_device_count == 1
    candidate = queue.candidates[0]
    assert candidate.operation == "power.set"
    assert candidate.ready_for_review is True
    assert candidate.blockers == []
    assert candidate.recovery_commands == [
        {"operation": "power.set", "parameters": {"on": False}}
    ]
    assert candidate.expected_ip == "192.168.99.50"
    assert candidate.expected_mac == "aa:bb:cc:dd:ee:ff"
    assert candidate.expected_model == "HS200"
    assert candidate.automatic_profile_creation_allowed is False
    assert queue.automatic_profile_creation_allowed is False


def test_already_reviewed_office_power_is_excluded():
    office = kasa_switch("0fc588a5-2fa1-4525-be67-d87fee017530")
    live = fresh_state(office.id, "kasa-local", {"power.on": False})
    queue = build_control_review_queue([office], {office.id: live})
    assert queue.candidate_count == 0


def test_upnp_volume_can_be_reviewable_while_transport_actions_are_blocked():
    tv = DeviceRecord(
        id="tv-1", names={"TV"}, model="TV100",
        ip_addresses={"192.168.99.60"}, mac_addresses={"10:20:30:40:50:60"},
        capabilities={"media.upnp_renderer"},
    )
    live = fresh_state(tv.id, "upnp-av", {
        "media.volume": 25,
        "media.transport_state": "STOPPED",
    })
    queue = build_control_review_queue([tv], {tv.id: live})
    by_operation = {item.operation: item for item in queue.candidates}
    assert by_operation["media.set_volume"].ready_for_review is True
    assert by_operation["media.set_volume"].recovery_commands == [
        {"operation": "media.set_volume", "parameters": {"volume": 25}}
    ]
    for operation in ("media.play", "media.pause", "media.stop"):
        assert by_operation[operation].ready_for_review is False
        assert any("recovery mapping" in blocker.lower() for blocker in by_operation[operation].blockers)


def test_ambiguous_identity_pins_fail_closed():
    device = kasa_switch()
    device.ip_addresses.add("192.168.99.51")
    live = fresh_state(device.id, "kasa-local", {"power.on": True})
    candidate = build_control_review_queue([device], {device.id: live}).candidates[0]
    assert candidate.ready_for_review is False
    assert candidate.expected_ip is None
    assert any("ambiguous" in blocker.lower() for blocker in candidate.blockers)


def test_wrong_state_source_blocks_review():
    device = kasa_switch()
    live = fresh_state(device.id, "other-provider", {"power.on": False})
    candidate = build_control_review_queue([device], {device.id: live}).candidates[0]
    assert candidate.ready_for_review is False
    assert candidate.state_source == "other-provider"
    assert any("source mismatch" in blocker.lower() for blocker in candidate.blockers)


def test_missing_live_state_blocks_review():
    device = kasa_switch()
    candidate = build_control_review_queue([device], {}).candidates[0]
    assert candidate.ready_for_review is False
    assert candidate.state_fresh is False
    assert any("baseline state" in blocker.lower() for blocker in candidate.blockers)


def test_review_candidates_rest_surface_is_get_only(monkeypatch):
    device = kasa_switch()

    async def list_devices():
        return [device]

    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    store = LiveStateStore()
    asyncio.run(store.update(device.id, "kasa-local", {"power.on": False}, stale_after_seconds=600))
    monkeypatch.setattr(app_module, "live_state", store)
    with TestClient(app) as client:
        response = client.get("/control-review-candidates")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200
    assert response.json()["candidate_count"] == 1
    assert response.json()["automatic_profile_creation_allowed"] is False
    assert set(schema["paths"]["/control-review-candidates"]) == {"get"}


async def _discoverer(sources, timeout, trigger):
    return {}


def test_mcp_review_queue_is_read_only():
    server = create_mcp_server(DeviceRegistry(), _discoverer, LiveStateStore())
    tools = asyncio.run(server.list_tools())
    names = {tool.name for tool in tools}
    assert "control_review_candidates" in names
    for name in (
        "approve_control_candidate", "create_control_profile",
        "arm_control_candidate", "execute_control_candidate",
    ):
        assert name not in names


def test_dimmer_brightness_requires_companion_power_recovery():
    device = DeviceRecord(
        id="dimmer-1", names={"Dimmer"}, model="KS230",
        ip_addresses={"192.168.99.70"}, mac_addresses={"01:23:45:67:89:ab"},
        capabilities={"kasa.local", "kasa.dimmer", "power.switch"},
    )
    live = fresh_state(device.id, "kasa-local", {
        "light.brightness": 34, "power.on": False,
    })
    by_operation = {
        item.operation: item
        for item in build_control_review_queue([device], {device.id: live}).candidates
    }
    brightness = by_operation["light.set_brightness"]
    assert brightness.ready_for_review is True
    assert brightness.companion_state == {"power.on": False}
    assert brightness.recovery_commands == [
        {"operation": "light.set_brightness", "parameters": {"brightness": 34}},
        {"operation": "power.set", "parameters": {"on": False}},
    ]


def test_dimmer_brightness_blocks_without_companion_power_state():
    device = DeviceRecord(
        id="dimmer-2", names={"Dimmer"}, model="KS230",
        ip_addresses={"192.168.99.71"}, mac_addresses={"01:23:45:67:89:ac"},
        capabilities={"kasa.local", "kasa.dimmer", "power.switch"},
    )
    live = fresh_state(device.id, "kasa-local", {"light.brightness": 50})
    by_operation = {
        item.operation: item
        for item in build_control_review_queue([device], {device.id: live}).candidates
    }
    brightness = by_operation["light.set_brightness"]
    assert brightness.ready_for_review is False
    assert any("companion recovery state" in blocker.lower() for blocker in brightness.blockers)


def test_stale_baseline_state_blocks_review():
    from datetime import timedelta
    from iot_discovery.live_state import utcnow

    device = kasa_switch()
    store = LiveStateStore()
    asyncio.run(store.update(
        device.id, "kasa-local", {"power.on": False},
        stale_after_seconds=1, observed_at=utcnow() - timedelta(seconds=30),
    ))
    live = asyncio.run(store.get(device.id))
    candidate = build_control_review_queue([device], {device.id: live}).candidates[0]
    assert candidate.ready_for_review is False
    assert candidate.state_fresh is False
    assert any("stale" in blocker.lower() for blocker in candidate.blockers)


def test_invalid_identity_is_not_ready():
    device = kasa_switch()
    device.ip_addresses = {"not-an-address"}
    device.mac_addresses = {"not-a-mac"}
    live = fresh_state(device.id, "kasa-local", {"power.on": False})
    candidate = build_control_review_queue([device], {device.id: live}).candidates[0]
    assert not candidate.ready_for_review
    assert candidate.expected_ip is None
    assert candidate.expected_mac is None


def test_invalid_baseline_cannot_produce_recovery():
    device = kasa_switch()
    live = fresh_state(device.id, "kasa-local", {"power.on": "false"})
    candidate = build_control_review_queue([device], {device.id: live}).candidates[0]
    assert not candidate.ready_for_review
    assert candidate.recovery_commands == []


def test_mac_case_variants_are_one_identity():
    device = kasa_switch()
    device.mac_addresses.add("AA:BB:CC:DD:EE:FF")
    live = fresh_state(device.id, "kasa-local", {"power.on": False})
    candidate = build_control_review_queue([device], {device.id: live}).candidates[0]
    assert candidate.ready_for_review


def test_rest_recomputes_stale_state(monkeypatch):
    from datetime import timedelta
    from iot_discovery.live_state import utcnow

    device = kasa_switch()
    async def list_devices():
        return [device]
    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    store = LiveStateStore()
    asyncio.run(store.update(device.id, "kasa-local", {"power.on": False},
                            stale_after_seconds=1, observed_at=utcnow() - timedelta(seconds=30)))
    monkeypatch.setattr(app_module, "live_state", store)
    with TestClient(app) as client:
        response = client.get("/control-review-candidates")
    assert response.json()["ready_for_review_count"] == 0
    assert response.json()["blocked_count"] == 1
