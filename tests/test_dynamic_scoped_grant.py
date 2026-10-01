from __future__ import annotations

from datetime import datetime, timezone

import pytest

from iot_discovery.control_sessions import SafeControlCommand, SafeControlProfile, SafeControlSession
from iot_discovery.dynamic_grant_bridge import grant_intent_digest
from iot_discovery.dynamic_quarantine_handoff import (
    CurrentDynamicQuarantineHandoffState,
    DynamicQuarantineHandoffEvent,
    quarantine_handoff_scope_digest,
)
from iot_discovery.dynamic_scoped_grant import (
    DynamicScopedGrantTokenStore,
    build_dynamic_scoped_grant_event,
    build_dynamic_scoped_grant_ledger_view,
    current_dynamic_scoped_grant_states,
    evaluate_dynamic_scoped_grant_admission,
)
from iot_discovery.dynamic_scoped_session import (
    build_dynamic_scoped_session_event,
    current_dynamic_scoped_session_states,
)


def _profile() -> SafeControlProfile:
    return SafeControlProfile(
        profile_id="dynamic-dimmer",
        display_name="Dynamic dimmer profile",
        device_id="device-1",
        adapter_id="kasa-local",
        operation="light.set_brightness",
        state_provider_id="kasa-local",
        target_parameters={"brightness": 50},
        expected_ip="192.0.2.10",
        expected_mac="00:11:22:33:44:55",
        expected_model="TEST",
        required_capabilities={"kasa.local", "kasa.dimmer"},
        required_state={"power.on": False},
    )


def _session() -> SafeControlSession:
    profile = _profile()
    return SafeControlSession(
        session_id="dynamic-dimmer:device-1",
        profile_id=profile.profile_id,
        created_at="2026-10-01T10:03:00Z",
        device_id=profile.device_id,
        device_name="Test dimmer",
        adapter_id=profile.adapter_id,
        operation=profile.operation,
        state_provider_id="kasa-local",
        target_parameters={"brightness": 50},
        baseline_parameters={"brightness": 75},
        state_key="light.brightness",
        baseline_value=75,
        target_value=50,
        baseline_state={"power.on": False},
        recovery_commands=[
            SafeControlCommand(
                operation="light.set_brightness",
                parameters={"brightness": 75},
            ),
            SafeControlCommand(operation="power.set", parameters={"on": False}),
        ],
        allowed_operations={"light.set_brightness", "power.set"},
        expected_ip=profile.expected_ip,
        expected_mac=profile.expected_mac,
        expected_model=profile.expected_model,
    )


def _handoff_event() -> DynamicQuarantineHandoffEvent:
    profile = _profile()
    return DynamicQuarantineHandoffEvent(
        event_id=50,
        recorded_at="2026-10-01T10:02:30+00:00",
        profile_id=profile.profile_id,
        action="handoff_authorized",
        grant_bridge_event_id=40,
        grant_bridge_evidence_fingerprint="bridge-evidence",
        authority_eligibility_event_id=30,
        registration_evidence_fingerprint="registration-evidence",
        activation_event_id=20,
        link_event_id=10,
        transition_event_id=15,
        device_id=profile.device_id,
        adapter_id=profile.adapter_id,
        operations=["light.set_brightness", "power.set"],
        parameters=dict(profile.target_parameters),
        intent_digest=grant_intent_digest(
            profile.device_id,
            profile.adapter_id,
            profile.operation,
            profile.target_parameters,
        ),
        scope_digest=quarantine_handoff_scope_digest(profile),
        expires_at="2026-10-01T10:04:00+00:00",
        evidence_fingerprint="handoff-evidence",
        profile=profile,
        handoff_authorized=True,
        metadata_only=True,
        runtime_quarantine_enforced=True,
    )


def _handoff_state() -> CurrentDynamicQuarantineHandoffState:
    return CurrentDynamicQuarantineHandoffState(
        profile_id="dynamic-dimmer",
        event_id=50,
        grant_bridge_event_id=40,
        current_grant_bridge_event_id=40,
        bridge_binding_current=True,
        scope_binding_current=True,
        unexpired=True,
        expires_at="2026-10-01T10:04:00+00:00",
        handoff_authorized=True,
    )


def _session_event():
    return build_dynamic_scoped_session_event(
        _handoff_event(),
        _handoff_state(),
        _session(),
        action="session_authorized",
        recorded_at="2026-10-01T10:03:00+00:00",
    ).model_copy(update={"event_id": 60})


def _session_state(event=None):
    event = event or _session_event()
    return current_dynamic_scoped_session_states(
        [event.model_dump(mode="json")],
        {50: _handoff_event()},
        {"dynamic-dimmer": _handoff_state()},
        now=datetime(2026, 10, 1, 10, 3, 10, tzinfo=timezone.utc),
    )["dynamic-dimmer"]


def _grant_event(*, token_digest: str = "a" * 64):
    session_event = _session_event()
    return build_dynamic_scoped_grant_event(
        session_event,
        _session_state(session_event),
        action="grant_issued",
        recorded_at="2026-10-01T10:03:10+00:00",
        token_digest=token_digest,
        operation="light.set_brightness",
        parameters={"brightness": 50},
    ).model_copy(update={"event_id": 70})


def test_target_grant_is_short_lived_single_use_and_non_executable() -> None:
    event = _grant_event()

    assert event.grant_issued is True
    assert event.command_purpose == "target"
    assert event.expires_at == "2026-10-01T10:03:40Z"
    assert event.single_use is True
    assert event.raw_token_persisted is False
    assert event.restart_invalidates_token is True
    assert event.execution_supported is False
    assert event.execution_authority_available is False
    assert event.control_authority_granted is False
    assert event.device_mutation_performed is False


def test_grant_admission_is_exact_and_target_only() -> None:
    session_event = _session_event()
    state = _session_state(session_event)

    target = evaluate_dynamic_scoped_grant_admission(
        session_event,
        state,
        operation="light.set_brightness",
        parameters={"brightness": 50},
    )
    assert target.issuance_ready is True
    assert target.command_purpose == "target"

    recovery = evaluate_dynamic_scoped_grant_admission(
        session_event,
        state,
        operation="light.set_brightness",
        parameters={"brightness": 75},
    )
    assert recovery.issuance_ready is False
    assert recovery.command_purpose == "recovery"
    assert any("target-only" in item for item in recovery.blockers)

    wrong = evaluate_dynamic_scoped_grant_admission(
        session_event,
        state,
        operation="light.set_brightness",
        parameters={"brightness": 51},
    )
    assert wrong.issuance_ready is False
    assert wrong.exact_command_match is False


def test_grant_builder_rejects_recovery_issuance() -> None:
    session_event = _session_event()
    with pytest.raises(ValueError, match="target-only"):
        build_dynamic_scoped_grant_event(
            session_event,
            _session_state(session_event),
            action="grant_issued",
            recorded_at="2026-10-01T10:03:10+00:00",
            token_digest="b" * 64,
            operation="light.set_brightness",
            parameters={"brightness": 75},
        )


def test_token_store_is_memory_only_and_single_use() -> None:
    now = datetime(2026, 10, 1, 10, 3, 10, tzinfo=timezone.utc).timestamp()
    store = DynamicScopedGrantTokenStore(clock=lambda: now)
    token, digest = store.issue(
        profile_id="dynamic-dimmer",
        scoped_session_event_id=60,
        intent_digest="intent-1",
        expires_at="2026-10-01T10:03:40Z",
    )

    assert token != digest
    assert digest in store.live_digests()
    assert store.consume(
        token,
        profile_id="dynamic-dimmer",
        scoped_session_event_id=60,
        intent_digest="intent-1",
    ) is True
    assert digest not in store.live_digests()
    assert store.consume(
        token,
        profile_id="dynamic-dimmer",
        scoped_session_event_id=60,
        intent_digest="intent-1",
    ) is False


def test_current_grant_requires_live_process_token_and_fails_closed_on_restart() -> None:
    event = _grant_event()
    session_event = _session_event()
    session_state = _session_state(session_event)
    row = event.model_dump(mode="json")

    live = current_dynamic_scoped_grant_states(
        [row],
        {60: session_event},
        {"dynamic-dimmer": session_state},
        {event.token_digest},
        now=datetime(2026, 10, 1, 10, 3, 20, tzinfo=timezone.utc),
    )["dynamic-dimmer"]
    assert live.grant_active is True
    assert live.token_live_in_process is True

    restarted = current_dynamic_scoped_grant_states(
        [row],
        {60: session_event},
        {"dynamic-dimmer": session_state},
        set(),
        now=datetime(2026, 10, 1, 10, 3, 20, tzinfo=timezone.utc),
    )["dynamic-dimmer"]
    assert restarted.token_live_in_process is False
    assert restarted.grant_active is False


def test_revoke_after_session_expiry_closes_ledger_without_execution() -> None:
    issued = _grant_event()
    session_event = _session_event()
    revoked = build_dynamic_scoped_grant_event(
        session_event,
        None,
        action="grant_revoked",
        recorded_at="2026-10-01T10:05:00+00:00",
        token_digest=issued.token_digest,
        operation=issued.operation,
        parameters=issued.parameters,
        prior_event=issued,
    ).model_copy(update={"event_id": 71})

    assert revoked.grant_issued is False
    assert revoked.execution_supported is False
    assert revoked.device_mutation_performed is False

    view = build_dynamic_scoped_grant_ledger_view(
        [issued.model_dump(mode="json"), revoked.model_dump(mode="json")],
        {60: session_event},
        {"dynamic-dimmer": _session_state(session_event)},
        {issued.token_digest},
        now=datetime(2026, 10, 1, 10, 5, 1, tzinfo=timezone.utc),
    )
    assert view.event_count == 2
    assert view.active_grant_count == 0
