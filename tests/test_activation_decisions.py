import asyncio
import sqlite3

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.activation_decisions import (
    activation_decision_evidence,
    activation_decision_fingerprint,
    latest_activation_decisions,
)
from iot_discovery.activation_prerequisites import build_activation_prerequisite_contracts
from iot_discovery.app import app
from iot_discovery.inactive_profile_readiness import (
    InactiveProfileReadiness,
    InactiveProfileReadinessSet,
)
from iot_discovery.live_state import LiveStateStore
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.operator_sessions import OperatorSessionStatus
from iot_discovery.persistence import SCHEMA_VERSION, SQLiteStore


def profile():
    return {
        "profile_id": "inactive-approved-test",
        "proposal_id": "reviewed-proposal-test",
        "registered_at": "2026-09-28T19:00:00+00:00",
        "review_decision_id": 42,
        "evidence_fingerprint": "a" * 64,
        "device_id": "switch-approved",
        "device_name": "Approved Switch",
        "adapter_id": "kasa-local",
        "operation": "power.set",
        "protocol": "kasa",
        "state_provider_id": "kasa-local",
        "expected_ip": "192.168.99.82",
        "expected_mac": "aa:bb:cc:dd:ee:82",
        "expected_model": "HS200",
        "required_capabilities": ["kasa.local", "power.switch"],
        "required_state_keys": ["power.on"],
        "target_parameters": {"on": True},
        "recovery_shape": [{"operation": "power.set", "parameter_keys": ["on"]}],
        "active": False,
        "armed": False,
        "activation_supported": False,
        "control_authority_granted": False,
    }


def readiness(current=True):
    p = profile()
    item = InactiveProfileReadiness(
        profile_id=p["profile_id"], proposal_id=p["proposal_id"],
        device_id=p["device_id"], device_name=p["device_name"],
        adapter_id=p["adapter_id"], operation=p["operation"],
        current=current, structural_match=current, target_contract_valid=current,
        blockers=[] if current else ["drift"],
    )
    return InactiveProfileReadinessSet(
        profile_count=1, current_count=int(current), blocked_count=int(not current), profiles=[item]
    )


def authenticated_operator(*args, **kwargs):
    return OperatorSessionStatus(
        authenticated=True,
        expires_at="2099-01-01T00:00:00Z",
        csrf_required=True,
        reason="ok",
    )


def test_schema_v9_activation_decision_ledger_is_append_only(tmp_path):
    store = SQLiteStore(tmp_path / "iot.db")
    p = profile()
    fingerprint = activation_decision_fingerprint(p)
    evidence = activation_decision_evidence(p)
    first = store.save_inactive_profile_activation_decision(
        profile_id=p["profile_id"], proposal_id=p["proposal_id"], decision="approved",
        evidence_fingerprint=fingerprint, evidence=evidence, note="approve",
    )
    second = store.save_inactive_profile_activation_decision(
        profile_id=p["profile_id"], proposal_id=p["proposal_id"], decision="rejected",
        evidence_fingerprint=fingerprint, evidence=evidence, note="reject",
    )
    history = store.inactive_profile_activation_decisions(latest_only=False)
    assert [item["id"] for item in history] == [second, first]
    latest = store.inactive_profile_activation_decisions(latest_only=True)
    assert len(latest) == 1 and latest[0]["id"] == second
    assert latest[0]["decision"] == "rejected"
    assert latest[0]["activation_performed"] is False
    assert latest[0]["promotion_performed"] is False
    assert latest[0]["control_authority_granted"] is False
    with sqlite3.connect(store.path) as connection:
        version = int(connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0])
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
    assert version == SCHEMA_VERSION == 13
    assert "inactive_profile_activation_decisions" in tables


def test_current_approved_decision_satisfies_only_approval_prerequisite():
    p = profile()
    fingerprint = activation_decision_fingerprint(p)
    record = {
        "id": 7, "profile_id": p["profile_id"], "proposal_id": p["proposal_id"],
        "decision": "approved", "evidence_fingerprint": fingerprint,
        "evidence": activation_decision_evidence(p), "note": None,
    }
    contract = build_activation_prerequisite_contracts(
        [p], readiness(True), [record]
    ).contracts[0]
    items = {item.key: item for item in contract.prerequisites}
    assert contract.activation_evidence_fingerprint == fingerprint
    assert contract.activation_decision_status == "approved"
    assert contract.activation_decision_id == 7
    assert contract.activation_decision_current is True
    assert items["activation.explicit_approval"].implemented is True
    assert items["activation.explicit_approval"].satisfied is True
    assert items["activation.executable_profile_promotion"].implemented is False
    assert items["activation.executable_profile_promotion"].satisfied is False
    assert contract.activation_supported is False
    assert contract.activation_ready is False
    assert contract.control_authority_granted is False

    stale = {**record, "id": 8, "evidence_fingerprint": "0" * 64}
    stale_contract = build_activation_prerequisite_contracts(
        [p], readiness(True), [stale]
    ).contracts[0]
    assert stale_contract.activation_decision_status == "stale"
    assert stale_contract.activation_decision_current is False
    assert {item.key: item for item in stale_contract.prerequisites}[
        "activation.explicit_approval"
    ].satisfied is False

    rejected = {**record, "id": 9, "decision": "rejected"}
    rejected_contract = build_activation_prerequisite_contracts(
        [p], readiness(True), [rejected]
    ).contracts[0]
    assert rejected_contract.activation_decision_status == "rejected"
    assert {item.key: item for item in rejected_contract.prerequisites}[
        "activation.explicit_approval"
    ].satisfied is False


def test_operator_activation_decision_is_metadata_only(monkeypatch):
    p = profile()
    fingerprint = activation_decision_fingerprint(p)
    rows = []

    monkeypatch.setattr(app_module.STORE, "inactive_control_profiles", lambda *, limit=1000: [p])
    monkeypatch.setattr(
        app_module.STORE, "inactive_profile_activation_decisions",
        lambda *, latest_only=True, limit=1000: list(reversed(rows))[:limit],
    )

    def save_decision(**kwargs):
        row = {
            "id": len(rows) + 1,
            "reviewed_at": "2026-09-28T19:05:00+00:00",
            **kwargs,
            "activation_performed": False,
            "promotion_performed": False,
            "control_authority_granted": False,
        }
        rows.append(row)
        return row["id"]

    monkeypatch.setattr(app_module.STORE, "save_inactive_profile_activation_decision", save_decision)
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    monkeypatch.setattr(
        app_module, "assess_inactive_profile_readiness",
        lambda records, proposals, contracts: readiness(True),
    )

    async def list_devices():
        return []

    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    monkeypatch.setattr(app_module, "live_state", LiveStateStore())
    monkeypatch.setattr(
        app_module.STORE, "control_review_decisions",
        lambda *, latest_only=True, limit=1000: [],
    )
    body = {
        "profile_id": p["profile_id"],
        "decision": "approved",
        "evidence_fingerprint": fingerprint,
        "note": "human approval metadata",
    }
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        response = client.post(
            "/operator/inactive-control-profile-activation-decisions",
            headers={"X-IOT-Operator-CSRF": "csrf"}, json=body,
        )
        listing = client.get("/inactive-control-profile-activation-decisions")
        stale = client.post(
            "/operator/inactive-control-profile-activation-decisions",
            headers={"X-IOT-Operator-CSRF": "csrf"},
            json={**body, "evidence_fingerprint": "0" * 64},
        )
        schema = client.get("/openapi.json").json()

    assert response.status_code == 200
    payload = response.json()
    assert payload["activation_approval_recorded"] is True
    assert payload["activation_performed"] is False
    assert payload["promotion_performed"] is False
    assert payload["control_authority_granted"] is False
    assert payload["device_mutation_performed"] is False
    assert listing.status_code == 200 and listing.json()["count"] == 1
    assert stale.status_code == 409
    assert set(schema["paths"]["/inactive-control-profile-activation-decisions"]) == {"get"}
    assert set(schema["paths"]["/operator/inactive-control-profile-activation-decisions"]) == {"post"}


def test_mcp_lists_decisions_but_has_no_activation_mutation_tool():
    p = profile()
    record = {
        "id": 3, "profile_id": p["profile_id"], "proposal_id": p["proposal_id"],
        "decision": "approved", "evidence_fingerprint": activation_decision_fingerprint(p),
        "evidence": activation_decision_evidence(p), "note": None,
    }
    async def discoverer(sources, timeout, trigger):
        return {}

    server = create_mcp_server(
        None, discoverer, None, None, None,
        lambda latest_only, limit: [record],
    )
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "inactive_control_profile_activation_decisions" in names
    assert "inactive_control_profile_activation_prerequisites" in names
    for name in (
        "record_inactive_control_profile_activation_decision",
        "approve_inactive_control_profile_activation",
        "promote_inactive_control_profile",
        "activate_inactive_control_profile",
        "arm_inactive_control_profile",
        "grant_inactive_control_profile",
    ):
        assert name not in names


def test_latest_activation_decision_selects_newest_per_profile():
    rows = [
        {"id": 1, "profile_id": "a", "decision": "approved"},
        {"id": 2, "profile_id": "a", "decision": "rejected"},
        {"id": 3, "profile_id": "b", "decision": "approved"},
    ]
    latest = latest_activation_decisions(rows)
    assert latest["a"]["id"] == 2
    assert latest["b"]["id"] == 3
