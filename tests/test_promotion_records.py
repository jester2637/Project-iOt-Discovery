import asyncio
import sqlite3

import pytest
from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.control_sessions import safe_control_profile_catalog
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.operator_sessions import OperatorSessionStatus
from iot_discovery.persistence import SCHEMA_VERSION, SQLiteStore
from iot_discovery.promotion_proposals import (
    ExecutableProfilePromotionProposal,
    ExecutableProfilePromotionProposalSet,
)
from iot_discovery.promotion_records import (
    build_inert_promotion_record,
    inert_promotion_record_id,
    render_inert_promotion_record,
)


def proposal():
    return ExecutableProfilePromotionProposal(
        promotion_proposal_id="promotion-test-123",
        inactive_profile_id="inactive-test-123",
        proposal_id="reviewed-test-123",
        activation_decision_id=17,
        activation_evidence_fingerprint="a" * 64,
        device_id="switch-test-123",
        device_name="Test Promotion Switch",
        adapter_id="kasa-local",
        operation="power.set",
        protocol="kasa",
        state_provider_id="kasa-local",
        expected_ip="192.168.99.88",
        expected_mac="aa:bb:cc:dd:ee:88",
        expected_model="HS200",
        required_capabilities=["kasa.local", "power.switch"],
        required_state_keys=["power.on"],
        target_parameters={"on": True},
        recovery_shape=[{"operation": "power.set", "parameter_keys": ["on"]}],
    )


def record():
    return build_inert_promotion_record(
        proposal(), recorded_at="2026-09-28T18:30:00+00:00"
    ).model_dump(mode="json")


def authenticated_operator(*args, **kwargs):
    return OperatorSessionStatus(
        authenticated=True,
        expires_at="2099-01-01T00:00:00Z",
        csrf_required=True,
        reason="ok",
    )


def test_inert_promotion_record_is_deterministic_and_never_executable():
    p = proposal()
    first = build_inert_promotion_record(p, recorded_at="2026-09-28T18:30:00+00:00")
    second = build_inert_promotion_record(p, recorded_at="2026-09-28T18:31:00+00:00")
    assert first.record_id == second.record_id == inert_promotion_record_id(p)
    rendered = render_inert_promotion_record(first.model_dump(mode="json"))
    assert rendered["structural_record_only"] is True
    assert rendered["executable_profile_registered"] is False
    assert rendered["executable_registry_linked"] is False
    assert rendered["armable"] is False
    assert rendered["promotion_supported"] is False
    assert rendered["promotion_performed"] is False
    assert rendered["activation_supported"] is False
    assert rendered["control_authority_granted"] is False
    assert first.record_id not in {item["profile_id"] for item in safe_control_profile_catalog()}


def test_schema_v10_persists_append_only_inert_promotion_record(tmp_path):
    store = SQLiteStore(tmp_path / "iot.db")
    r = record()
    store.save_inert_promotion_record(r)
    assert store.inert_promotion_records() == [r]
    with pytest.raises(sqlite3.IntegrityError):
        store.save_inert_promotion_record({**r, "record_id": "promotion-record-other"})
    with sqlite3.connect(store.path) as connection:
        version = int(connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0])
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
    assert version == SCHEMA_VERSION == 11
    assert "inert_promotion_records" in tables


def test_operator_records_current_promotion_as_inert_metadata_only(monkeypatch):
    p = proposal()
    rows = []

    async def current_proposals():
        return ExecutableProfilePromotionProposalSet(proposal_count=1, proposals=[p])

    monkeypatch.setattr(app_module, "_current_promotion_proposals", current_proposals)
    monkeypatch.setattr(app_module.STORE, "inert_promotion_records", lambda *, limit=1000: list(rows))
    monkeypatch.setattr(app_module.STORE, "save_inert_promotion_record", lambda item: rows.append(dict(item)))
    body = {"promotion_proposal_id": p.promotion_proposal_id}

    with TestClient(app, base_url="https://iot.test") as client:
        blocked = client.post("/operator/inactive-control-profile-promotion-records", json=body)
    assert blocked.status_code == 403

    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        response = client.post(
            "/operator/inactive-control-profile-promotion-records",
            headers={"X-IOT-Operator-CSRF": "csrf"}, json=body,
        )
        listing = client.get("/inactive-control-profile-promotion-records")
        duplicate = client.post(
            "/operator/inactive-control-profile-promotion-records",
            headers={"X-IOT-Operator-CSRF": "csrf"}, json=body,
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["promotion_recorded"] is True
    assert payload["executable_profile_registered"] is False
    assert payload["executable_registry_linked"] is False
    assert payload["promotion_performed"] is False
    assert payload["activation_performed"] is False
    assert payload["control_authority_granted"] is False
    assert payload["device_mutation_performed"] is False
    assert listing.status_code == 200 and listing.json()["count"] == 1
    assert listing.json()["promotion_supported"] is False
    assert duplicate.status_code == 409


def test_rest_and_mcp_expose_recording_boundary_without_executable_registry_mutation():
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()
    assert set(schema["paths"]["/inactive-control-profile-promotion-records"]) == {"get"}
    assert set(schema["paths"]["/operator/inactive-control-profile-promotion-records"]) == {"post"}
    paths = set(schema["paths"])
    for path in (
        "/operator/inactive-control-profile-promotion-records/{record_id}/activate",
        "/operator/inactive-control-profile-promotion-records/{record_id}/arm",
        "/operator/inactive-control-profile-promotion-records/{record_id}/register-executable",
    ):
        assert path not in paths

    async def discoverer(sources, timeout, trigger):
        return {}

    server = create_mcp_server(
        None, discoverer, promotion_record_loader=lambda limit: [record()]
    )
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "inactive_control_profile_promotion_records" in names
    for name in (
        "record_inert_promotion", "register_executable_profile",
        "promote_inactive_control_profile", "activate_inactive_control_profile",
        "arm_inactive_control_profile", "grant_inactive_control_profile",
    ):
        assert name not in names
