import asyncio
import sqlite3

import pytest
from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.control_sessions import SafeControlProfile
from iot_discovery.dynamic_execution_links import DynamicExecutionLinkEvent
from iot_discovery.dynamic_execution_lifecycle import (
    DynamicExecutionLifecycleItem, DynamicExecutionLifecycleSet,
)
from iot_discovery.dynamic_physical_control_authorization import (
    CurrentDynamicPhysicalControlTransitionState,
    build_dynamic_physical_control_transition_event,
    current_transition_states,
)
from iot_discovery.dynamic_physical_control_prerequisites import (
    DynamicPhysicalControlTransitionContract, DynamicPhysicalControlTransitionContractSet,
    build_dynamic_physical_control_transition_contracts,
)
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.persistence import SCHEMA_VERSION, SQLiteStore


PROFILE_ID = "dynamic-transition-test"


def profile():
    return SafeControlProfile(
        profile_id=PROFILE_ID, display_name="Transition test",
        device_id="switch-transition-test", adapter_id="kasa-local",
        operation="power.set", state_provider_id="kasa-local",
        target_parameters={"on": False}, required_state={"power.on": True},
    )


def link_event(event_id=10, *, action="linked"):
    return DynamicExecutionLinkEvent(
        event_id=event_id, recorded_at="2026-09-29T20:00:00+00:00",
        profile_id=PROFILE_ID, action=action, evidence_fingerprint="b" * 64,
        dynamic_profile_current=True, profile=profile(),
        execution_lookup_linked=(action == "linked"),
    )


def contract():
    return DynamicPhysicalControlTransitionContract(
        profile_id=PROFILE_ID, device_id="switch-transition-test",
        adapter_id="kasa-local", operation="power.set",
        lifecycle_stage="linked_quarantined", linked_quarantined=True,
    )


def safety(**overrides):
    values = dict(
        physical_control_enabled=False, control_scopes_empty=True,
        operator_broker_enabled=False, operator_lease_active=False,
        control_credential_configured=False, provider_executor_enabled=False,
    )
    values.update(overrides)
    return values


def authorize_event(event_id=10):
    event = build_dynamic_physical_control_transition_event(
        profile(), contract(), link_event(event_id),
        action="transition_authorized", recorded_at="2026-09-29T20:01:00+00:00",
        **safety(),
    )
    event.event_id = 1
    return event


def test_schema_v13_adds_transition_ledger(tmp_path):
    store = SQLiteStore(tmp_path / "iot.db")
    with sqlite3.connect(store.path) as connection:
        version = int(connection.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0])
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert SCHEMA_VERSION == 13
    assert version == 13
    assert "dynamic_physical_transition_events" in tables


def test_authorization_is_metadata_only_and_runtime_quarantine_stays_enforced():
    event = authorize_event()
    assert event.transition_authorized is True
    assert event.quarantine_release_recorded is False
    assert event.runtime_quarantine_enforced is True
    assert event.physical_control_transition_performed is False
    assert event.control_authority_granted is False
    assert event.device_mutation_performed is False


def test_quarantine_release_requires_current_authorization():
    with pytest.raises(ValueError, match="requires current transition authorization"):
        build_dynamic_physical_control_transition_event(
            profile(), contract(), link_event(), action="quarantine_released",
            recorded_at="2026-09-29T20:02:00+00:00", **safety(),
        )


def test_quarantine_release_stays_metadata_only():
    authorized = authorize_event()
    prior = CurrentDynamicPhysicalControlTransitionState(
        profile_id=PROFILE_ID, event_id=authorized.event_id, link_event_id=10,
        current_link_event_id=10, current_link_binding=True, transition_authorized=True,
    )
    released = build_dynamic_physical_control_transition_event(
        profile(), contract(), link_event(), action="quarantine_released",
        recorded_at="2026-09-29T20:02:00+00:00", prior_state=prior, **safety(),
    )
    assert released.transition_authorized is True
    assert released.quarantine_release_recorded is True
    assert released.runtime_quarantine_enforced is True
    assert released.physical_control_transition_performed is False
    assert released.control_authority_granted is False


def test_relink_invalidates_old_authorization():
    authorized = authorize_event()
    state = current_transition_states(
        [authorized.model_dump(mode="json")], {PROFILE_ID: link_event(11)}
    )[PROFILE_ID]
    assert state.link_event_id == 10
    assert state.current_link_event_id == 11
    assert state.current_link_binding is False
    assert state.transition_authorized is False
    assert state.quarantine_release_recorded is False


def test_revocation_can_close_stale_or_unsafe_authorization():
    revoked = build_dynamic_physical_control_transition_event(
        profile(), None, link_event(), action="transition_authorization_revoked",
        recorded_at="2026-09-29T20:03:00+00:00",
        **safety(**{"physical_control_enabled": True}),
    )
    assert revoked.transition_authorized is False
    assert revoked.quarantine_release_recorded is False
    assert revoked.control_authority_granted is False


def test_transition_ledger_is_append_only_and_latest_state_is_returned(tmp_path):
    store = SQLiteStore(tmp_path / "iot.db")
    link_id = store.save_dynamic_execution_link_event(
        link_event(event_id=None).model_dump(mode="json")
    )
    first = authorize_event(link_id).model_dump(mode="json")
    first_id = store.save_dynamic_physical_transition_event(first)
    first["event_id"] = first_id
    revoke = build_dynamic_physical_control_transition_event(
        profile(), None, link_event(link_id), action="transition_authorization_revoked",
        recorded_at="2026-09-29T20:04:00+00:00", **safety(),
    ).model_dump(mode="json")
    second_id = store.save_dynamic_physical_transition_event(revoke)
    assert second_id > first_id
    history = store.dynamic_physical_transition_events(latest_only=False)
    assert [item["event_id"] for item in history] == [second_id, first_id]
    latest = store.dynamic_physical_transition_events(latest_only=True)
    assert len(latest) == 1
    assert latest[0]["event_id"] == second_id
    assert latest[0]["action"] == "transition_authorization_revoked"


def test_prerequisite_contract_reflects_authorization_and_release_but_not_activation():
    lifecycle_item = DynamicExecutionLifecycleItem(
        profile_id=PROFILE_ID, device_id="switch-transition-test",
        adapter_id="kasa-local", operation="power.set",
        lifecycle_stage="linked_quarantined", runtime_linked=True, ledger_linked=True,
        reconciliation_healthy=True, next_safe_action="Remain quarantined.",
    )
    lifecycle = DynamicExecutionLifecycleSet(
        profile_count=1, linked_quarantined_count=1, profiles=[lifecycle_item]
    )
    result = build_dynamic_physical_control_transition_contracts(
        lifecycle, physical_control_enabled=False, control_scopes_empty=True,
        operator_broker_enabled=False, operator_lease_active=False,
        control_credential_configured=False,
        provider_executor_enabled_by_adapter={"kasa-local": False},
        explicit_transition_authorization_supported=True,
        audited_quarantine_release_available=True,
        audited_activation_state_available=False,
        transition_authorized_by_profile={PROFILE_ID: True},
        quarantine_release_by_profile={PROFILE_ID: True},
    )
    item = result.contracts[0]
    prereqs = {entry.key: entry for entry in item.prerequisites}
    assert prereqs["transition.explicit_user_authorization"].satisfied is True
    assert prereqs["transition.audited_quarantine_release"].satisfied is True
    assert prereqs["transition.audited_activation_state"].implemented is False
    assert item.runtime_quarantine_enforced is True
    assert item.physical_control_transition_supported is False
    assert item.activation_supported is False
    assert item.control_authority_granted is False


def test_rest_surfaces_are_read_only_and_operator_mutation_requires_session():
    with TestClient(app) as client:
        events_response = client.get("/dynamic-executable-profile-physical-control-transition-events")
        state_response = client.get("/dynamic-executable-profile-physical-control-transition-state")
        unauthorized = client.post(
            f"/operator/dynamic-executable-profiles/{PROFILE_ID}/physical-control-transition",
            json={"action": "transition_authorized"},
        )
        schema = client.get("/openapi.json").json()
    assert events_response.status_code == 200
    assert state_response.status_code == 200
    assert unauthorized.status_code in {401, 403}
    assert set(schema["paths"]["/dynamic-executable-profile-physical-control-transition-events"]) == {"get"}
    assert set(schema["paths"]["/dynamic-executable-profile-physical-control-transition-state"]) == {"get"}
    assert set(schema["paths"]["/operator/dynamic-executable-profiles/{profile_id}/physical-control-transition"]) == {"post"}


def test_mcp_exposes_transition_metadata_read_only():
    async def discoverer(sources, timeout, trigger):
        return {}
    server = create_mcp_server(None, discoverer)
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "dynamic_executable_profile_physical_control_transition_events" in names
    assert "dynamic_executable_profile_physical_control_transition_state" in names
    for forbidden in (
        "authorize_dynamic_executable_profile_physical_control",
        "release_dynamic_executable_profile_quarantine",
        "arm_dynamic_executable_profile",
        "activate_dynamic_executable_profile",
    ):
        assert forbidden not in names


def test_operator_sequence_is_append_only_metadata_only(monkeypatch, tmp_path):
    store = SQLiteStore(tmp_path / "iot.db")
    raw_profile = {
        "profile_id": PROFILE_ID, "registration_contract_id": "registration-test",
        "promotion_record_id": "promotion-test", "registered_at": "2026-09-29T20:00:00+00:00",
        "profile": profile().model_dump(mode="json"),
    }
    store.save_dynamic_executable_profile(raw_profile)
    linked = link_event(event_id=None).model_dump(mode="json")
    link_id = store.save_dynamic_execution_link_event(linked)

    async def current_contracts():
        return DynamicPhysicalControlTransitionContractSet(
            contract_count=1, contracts=[contract()]
        )

    async def current_readiness():
        return None

    monkeypatch.setattr(app_module, "STORE", store)
    monkeypatch.setattr(app_module, "_require_operator_session", lambda *args, **kwargs: None)
    monkeypatch.setattr(app_module, "_current_dynamic_physical_control_transition_prerequisites", current_contracts)
    monkeypatch.setattr(app_module, "_current_dynamic_executable_profile_readiness", current_readiness)
    monkeypatch.setattr(
        app_module, "_dynamic_execution_safety",
        lambda _readiness: {
            "physical_control_enabled": False, "control_scopes_empty": True,
            "operator_broker_enabled": False, "operator_lease_active": False,
            "control_credential_configured": False,
            "provider_executor_enabled_by_adapter": {"kasa-local": False},
        },
    )

    def request(action):
        return app_module.DynamicPhysicalControlTransitionRequest(action=action)

    authorized = asyncio.run(app_module.operator_dynamic_physical_control_transition(
        PROFILE_ID, request("transition_authorized"), None, None
    ))
    assert authorized["current_state"]["transition_authorized"] is True
    assert authorized["runtime_quarantine_enforced"] is True
    assert authorized["control_authority_granted"] is False

    released = asyncio.run(app_module.operator_dynamic_physical_control_transition(
        PROFILE_ID, request("quarantine_released"), None, None
    ))
    assert released["current_state"]["quarantine_release_recorded"] is True
    assert released["physical_control_transition_performed"] is False

    restored = asyncio.run(app_module.operator_dynamic_physical_control_transition(
        PROFILE_ID, request("quarantine_restored"), None, None
    ))
    assert restored["current_state"]["transition_authorized"] is True
    assert restored["current_state"]["quarantine_release_recorded"] is False

    revoked = asyncio.run(app_module.operator_dynamic_physical_control_transition(
        PROFILE_ID, request("transition_authorization_revoked"), None, None
    ))
    assert revoked["current_state"]["transition_authorized"] is False
    history = store.dynamic_physical_transition_events(latest_only=False)
    assert [item["action"] for item in history] == [
        "transition_authorization_revoked", "quarantine_restored",
        "quarantine_released", "transition_authorized",
    ]
    assert all(item["link_event_id"] == link_id for item in history)
    assert all(item["runtime_quarantine_enforced"] is True for item in history)
    assert all(item["control_authority_granted"] is False for item in history)
