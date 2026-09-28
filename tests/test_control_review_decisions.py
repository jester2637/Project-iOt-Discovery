import asyncio
import sqlite3

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.control_review import build_control_review_queue
from iot_discovery.control_review_decisions import (
    candidate_review_evidence,
    candidate_review_fingerprint,
    decorate_control_review_queue,
)
from iot_discovery.live_state import LiveStateStore
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.models import DeviceRecord, DiscoverySource, Observation
from iot_discovery.operator_sessions import OperatorSessionStatus
from iot_discovery.persistence import SCHEMA_VERSION, SQLiteStore
from iot_discovery.registry import DeviceRegistry


def authenticated_operator(*args, **kwargs):
    return OperatorSessionStatus(
        authenticated=True, expires_at="2099-01-01T00:00:00Z",
        csrf_required=True, reason="Operator session accepted.",
    )


def kasa_switch(device_id="switch-1"):
    return DeviceRecord(
        id=device_id, names={"Test Switch"}, model="HS200",
        ip_addresses={"192.168.99.50"}, mac_addresses={"aa:bb:cc:dd:ee:ff"},
        capabilities={"kasa.local", "power.switch"},
    )


def fresh_state(device_id, value=False):
    store = LiveStateStore()
    return asyncio.run(store.update(
        device_id, "kasa-local", {"power.on": value}, stale_after_seconds=600,
    ))


def candidate_for(device, value=False):
    live = fresh_state(device.id, value)
    return build_control_review_queue([device], {device.id: live}).candidates[0]


def test_review_fingerprint_ignores_transient_value_but_binds_identity():
    device = kasa_switch()
    off = candidate_for(device, False)
    on = candidate_for(device, True)
    assert candidate_review_fingerprint(off) == candidate_review_fingerprint(on)
    changed = device.model_copy(deep=True)
    changed.mac_addresses = {"aa:bb:cc:dd:ee:01"}
    changed_candidate = candidate_for(changed, False)
    assert candidate_review_fingerprint(off) != candidate_review_fingerprint(changed_candidate)


def test_decorated_queue_marks_current_approval_and_stale_evidence():
    device = kasa_switch()
    live = fresh_state(device.id, False)
    queue = build_control_review_queue([device], {device.id: live})
    candidate = queue.candidates[0]
    fingerprint = candidate_review_fingerprint(candidate)
    record = {
        "id": 9, "reviewed_at": "2026-09-27T15:00:00+00:00",
        "device_id": device.id, "device_name": device.display_name,
        "adapter_id": candidate.adapter_id, "operation": candidate.operation,
        "decision": "approved", "evidence_fingerprint": fingerprint,
        "evidence": candidate_review_evidence(candidate), "note": "reviewed",
    }
    decorated = decorate_control_review_queue(queue, [record])
    current = decorated["candidates"][0]
    assert current["review_status"] == "approved"
    assert current["review_evidence_current"] is True
    assert current["profile_registered"] is False
    assert current["control_authority_granted"] is False
    changed = device.model_copy(deep=True)
    changed.model = "HS200-v2"
    changed_queue = build_control_review_queue([changed], {changed.id: fresh_state(changed.id, True)})
    stale = decorate_control_review_queue(changed_queue, [record])["candidates"][0]
    assert stale["review_status"] == "stale"
    assert stale["review_evidence_current"] is False


def test_schema_v7_control_review_ledger_is_append_only_and_latest_selects_newest(tmp_path):
    store = SQLiteStore(tmp_path / "iot.db")
    registry = DeviceRegistry(store)
    device = asyncio.run(registry.ingest(Observation(
        source=DiscoverySource.KASA, names={"Test Switch"}, model="HS200",
        ip_addresses={"192.168.99.50"}, mac_addresses={"aa:bb:cc:dd:ee:ff"},
        capabilities={"kasa.local", "power.switch"},
    )))
    first = store.save_control_review_decision(
        device_id=device.id, device_name=device.display_name,
        adapter_id="kasa-local", operation="power.set", decision="approved",
        evidence_fingerprint="a" * 64, evidence={"version": 1}, note="first",
    )
    second = store.save_control_review_decision(
        device_id=device.id, device_name=device.display_name,
        adapter_id="kasa-local", operation="power.set", decision="rejected",
        evidence_fingerprint="b" * 64, evidence={"version": 2}, note="second",
    )
    assert second > first
    with sqlite3.connect(store.path) as connection:
        version = int(connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0])
    assert version == SCHEMA_VERSION == 11
    history = store.control_review_decisions(latest_only=False)
    assert [item["id"] for item in history] == [second, first]
    latest = store.control_review_decisions(latest_only=True)
    assert len(latest) == 1
    assert latest[0]["id"] == second
    assert latest[0]["decision"] == "rejected"
    assert latest[0]["evidence"] == {"version": 2}
    assert latest[0]["profile_registered"] is False
    assert latest[0]["control_authority_granted"] is False
    asyncio.run(registry.clear())
    retained = store.control_review_decisions(latest_only=False)
    assert [item["id"] for item in retained] == [second, first]


def install_review_fixture(monkeypatch, *, live_values=None):
    device = kasa_switch()
    async def list_devices():
        return [device]

    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    state_store = LiveStateStore()
    if live_values is not None:
        asyncio.run(state_store.update(
            device.id, "kasa-local", live_values, stale_after_seconds=600,
        ))
    monkeypatch.setattr(app_module, "live_state", state_store)
    records = []

    def load_decisions(*, latest_only=True, limit=100):
        ordered = sorted(records, key=lambda item: item["id"], reverse=True)
        if not latest_only:
            return ordered[:limit]
        latest = {}
        for item in ordered:
            key = (item["device_id"], item["adapter_id"], item["operation"])
            latest.setdefault(key, item)
        return list(latest.values())[:limit]

    def save_decision(**kwargs):
        decision_id = len(records) + 1
        record = {
            "id": decision_id,
            "reviewed_at": "2026-09-27T15:30:00+00:00",
            "profile_registered": False,
            "control_authority_granted": False,
            **kwargs,
        }
        records.append(record)
        return decision_id

    monkeypatch.setattr(app_module.STORE, "control_review_decisions", load_decisions)
    monkeypatch.setattr(app_module.STORE, "save_control_review_decision", save_decision)
    return device, state_store, records


def review_body(candidate, decision="approved", note="looks good"):
    return {
        "device_id": candidate["device_id"],
        "adapter_id": candidate["adapter_id"],
        "operation": candidate["operation"],
        "decision": decision,
        "evidence_fingerprint": candidate["evidence_fingerprint"],
        "note": note,
    }


def test_operator_review_requires_session_and_records_metadata_only(monkeypatch):
    _, _, records = install_review_fixture(monkeypatch, live_values={"power.on": False})
    with TestClient(app, base_url="https://iot.test") as client:
        candidate = client.get("/control-review-candidates").json()["candidates"][0]
        blocked = client.post("/operator/control-review-decisions", json=review_body(candidate))
    assert blocked.status_code == 403
    assert records == []

    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        response = client.post(
            "/operator/control-review-decisions",
            headers={"X-IOT-Operator-CSRF": "csrf"},
            json=review_body(candidate),
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["record"]["decision"] == "approved"
    assert payload["candidate"]["review_status"] == "approved"
    assert payload["device_mutation_performed"] is False
    assert payload["profile_creation_performed"] is False
    assert payload["control_authority_granted"] is False
    assert len(records) == 1
    assert records[0]["profile_registered"] is False
    assert records[0]["control_authority_granted"] is False


def test_stale_browser_fingerprint_is_rejected_without_ledger_write(monkeypatch):
    _, _, records = install_review_fixture(monkeypatch, live_values={"power.on": False})
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        candidate = client.get("/control-review-candidates").json()["candidates"][0]
        body = review_body(candidate)
        body["evidence_fingerprint"] = "0" * 64
        response = client.post(
            "/operator/control-review-decisions",
            headers={"X-IOT-Operator-CSRF": "csrf"}, json=body,
        )
    assert response.status_code == 409
    assert "evidence changed" in response.json()["detail"].lower()
    assert records == []


def test_blocked_candidate_cannot_be_approved_but_can_be_rejected(monkeypatch):
    _, _, records = install_review_fixture(monkeypatch, live_values=None)
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        candidate = client.get("/control-review-candidates").json()["candidates"][0]
        assert candidate["ready_for_review"] is False
        approved = client.post(
            "/operator/control-review-decisions",
            headers={"X-IOT-Operator-CSRF": "csrf"}, json=review_body(candidate),
        )
        rejected = client.post(
            "/operator/control-review-decisions",
            headers={"X-IOT-Operator-CSRF": "csrf"},
            json=review_body(candidate, decision="rejected", note="insufficient evidence"),
        )
    assert approved.status_code == 409
    assert rejected.status_code == 200
    assert len(records) == 1
    assert rejected.json()["candidate"]["review_status"] == "rejected"


async def _discoverer(sources, timeout, trigger):
    return {}


def test_mcp_review_ledger_remains_read_only():
    decisions = [{"id": 1, "decision": "approved"}]
    server = create_mcp_server(
        DeviceRegistry(), _discoverer, LiveStateStore(),
        lambda latest_only, limit: decisions[:limit],
    )
    tools = asyncio.run(server.list_tools())
    names = {tool.name for tool in tools}
    assert "control_review_decisions" in names
    assert "control_review_candidates" in names
    for name in (
        "approve_control_candidate", "reject_control_candidate",
        "record_control_review_decision", "create_control_profile",
        "arm_control_candidate", "execute_control_candidate",
    ):
        assert name not in names


def test_review_decisions_rest_history_is_read_only(monkeypatch):
    _, _, records = install_review_fixture(monkeypatch, live_values={"power.on": False})
    records.append({
        "id": 1, "reviewed_at": "2026-09-27T15:30:00+00:00",
        "device_id": "switch-1", "device_name": "Test Switch",
        "adapter_id": "kasa-local", "operation": "power.set",
        "decision": "approved", "evidence_fingerprint": "a" * 64,
        "evidence": {}, "note": None, "profile_registered": False,
        "control_authority_granted": False,
    })
    with TestClient(app) as client:
        response = client.get("/control-review-decisions")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200
    assert response.json()["count"] == 1
    assert response.json()["profile_creation_performed"] is False
    assert response.json()["control_authority_granted"] is False
    assert set(schema["paths"]["/control-review-decisions"]) == {"get"}


def test_review_fingerprint_binds_recovery_order_and_parameter_shape():
    device = DeviceRecord(
        id="dimmer-1", names={"Dimmer"}, model="KS230",
        ip_addresses={"192.168.99.70"}, mac_addresses={"01:23:45:67:89:ab"},
        capabilities={"kasa.local", "kasa.dimmer", "power.switch"},
    )
    store = LiveStateStore()
    live = asyncio.run(store.update(
        device.id, "kasa-local", {"light.brightness": 34, "power.on": False},
        stale_after_seconds=600,
    ))
    candidate = next(
        item for item in build_control_review_queue([device], {device.id: live}).candidates
        if item.operation == "light.set_brightness"
    )
    baseline = candidate_review_fingerprint(candidate)
    different_values = candidate.model_copy(deep=True)
    different_values.recovery_commands[0]["parameters"]["brightness"] = 99
    assert candidate_review_fingerprint(different_values) == baseline
    reordered = candidate.model_copy(deep=True)
    reordered.recovery_commands = list(reversed(reordered.recovery_commands))
    assert candidate_review_fingerprint(reordered) != baseline
    changed_shape = candidate.model_copy(deep=True)
    changed_shape.recovery_commands[0]["parameters"]["extra"] = True
    assert candidate_review_fingerprint(changed_shape) != baseline


def test_v6_database_migrates_control_review_ledger_additively(tmp_path):
    path = tmp_path / "v6.db"
    with sqlite3.connect(path) as connection:
        connection.executescript("""
        CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO schema_meta(key, value) VALUES('schema_version', '6');
        CREATE TABLE devices (
            id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
            last_seen TEXT NOT NULL, record_json TEXT NOT NULL
        );
        """)
    SQLiteStore(path)
    with sqlite3.connect(path) as connection:
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        version = int(connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0])
    assert version == SCHEMA_VERSION == 11
    assert "control_review_decisions" in tables
    assert "inactive_control_profiles" in tables
    assert "inactive_profile_activation_decisions" in tables
