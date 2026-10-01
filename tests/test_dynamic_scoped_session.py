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
from iot_discovery.dynamic_scoped_session import (
    build_dynamic_scoped_session_event,
    build_dynamic_scoped_session_ledger_view,
    current_dynamic_scoped_session_states,
    evaluate_dynamic_scoped_session_admission,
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


def _session(*, baseline_brightness: int = 75) -> SafeControlSession:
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
        baseline_parameters={"brightness": baseline_brightness},
        state_key="light.brightness",
        baseline_value=baseline_brightness,
        target_value=50,
        baseline_state={"power.on": False},
        recovery_commands=[
            SafeControlCommand(
                operation="light.set_brightness",
                parameters={"brightness": baseline_brightness},
            ),
            SafeControlCommand(operation="power.set", parameters={"on": False}),
        ],
        allowed_operations={"light.set_brightness", "power.set"},
        expected_ip=profile.expected_ip,
        expected_mac=profile.expected_mac,
        expected_model=profile.expected_model,
    )


def _handoff_event(*, event_id: int = 50) -> DynamicQuarantineHandoffEvent:
    profile = _profile()
    return DynamicQuarantineHandoffEvent(
        event_id=event_id,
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


def _handoff_state(*, event_id: int = 50, authorized: bool = True) -> CurrentDynamicQuarantineHandoffState:
    return CurrentDynamicQuarantineHandoffState(
        profile_id="dynamic-dimmer",
        event_id=event_id,
        grant_bridge_event_id=40,
        current_grant_bridge_event_id=40,
        bridge_binding_current=True,
        scope_binding_current=True,
        unexpired=True,
        expires_at="2026-10-01T10:04:00+00:00",
        handoff_authorized=authorized,
    )


def _authorized(*, prior=None):
    return build_dynamic_scoped_session_event(
        _handoff_event(),
        _handoff_state(),
        _session(),
        action="session_authorized",
        recorded_at="2026-10-01T10:03:00+00:00",
        prior_event=prior,
    ).model_copy(update={"event_id": 60})


def test_scoped_session_seals_fresh_target_and_recovery_intents_without_execution() -> None:
    event = _authorized()

    assert event.session_authorized is True
    assert event.expires_at == _handoff_event().expires_at
    assert [item.purpose for item in event.commands] == ["target", "recovery", "recovery"]
    assert [item.operation for item in event.commands] == [
        "light.set_brightness", "light.set_brightness", "power.set"
    ]
    assert event.commands[0].parameters == {"brightness": 50}
    assert event.commands[1].parameters == {"brightness": 75}
    assert event.commands[2].parameters == {"on": False}
    assert event.fresh_baseline_bound is True
    assert event.generic_control_policy_reuse_allowed is False
    assert event.control_grant_issuance_supported is False
    assert event.control_grant_issued is False
    assert event.execution_supported is False
    assert event.control_authority_granted is False
    assert event.device_mutation_performed is False


def test_scoped_session_requires_current_handoff_and_matching_fresh_session() -> None:
    handoff = _handoff_event()

    with pytest.raises(ValueError, match="current quarantine-handoff state"):
        build_dynamic_scoped_session_event(
            handoff,
            None,
            _session(),
            action="session_authorized",
            recorded_at="2026-10-01T10:03:00+00:00",
        )

    bad = _session().model_copy(update={"device_id": "other-device"})
    with pytest.raises(ValueError, match="does not match the sealed"):
        build_dynamic_scoped_session_event(
            handoff,
            _handoff_state(),
            bad,
            action="session_authorized",
            recorded_at="2026-10-01T10:03:00+00:00",
        )


def test_scoped_session_admission_requires_exact_target_or_recovery_parameters() -> None:
    event = _authorized()
    states = current_dynamic_scoped_session_states(
        [event.model_dump(mode="json")],
        {50: _handoff_event()},
        {"dynamic-dimmer": _handoff_state()},
        now=datetime(2026, 10, 1, 10, 3, 30, tzinfo=timezone.utc),
    )
    state = states["dynamic-dimmer"]

    target = evaluate_dynamic_scoped_session_admission(
        event,
        state,
        operation="light.set_brightness",
        parameters={"brightness": 50},
    )
    assert target.admission_ready is True
    assert target.command_purpose == "target"

    recovery = evaluate_dynamic_scoped_session_admission(
        event,
        state,
        operation="light.set_brightness",
        parameters={"brightness": 75},
    )
    assert recovery.admission_ready is True
    assert recovery.command_purpose == "recovery"

    wrong = evaluate_dynamic_scoped_session_admission(
        event,
        state,
        operation="light.set_brightness",
        parameters={"brightness": 76},
    )
    assert wrong.admission_ready is False
    assert wrong.exact_command_match is False


def test_scoped_session_fails_closed_on_expiry_or_handoff_drift() -> None:
    event = _authorized()
    row = event.model_dump(mode="json")

    live = current_dynamic_scoped_session_states(
        [row],
        {50: _handoff_event()},
        {"dynamic-dimmer": _handoff_state()},
        now=datetime(2026, 10, 1, 10, 3, 30, tzinfo=timezone.utc),
    )["dynamic-dimmer"]
    assert live.session_authorized is True

    expired = current_dynamic_scoped_session_states(
        [row],
        {50: _handoff_event()},
        {"dynamic-dimmer": _handoff_state()},
        now=datetime(2026, 10, 1, 10, 4, 1, tzinfo=timezone.utc),
    )["dynamic-dimmer"]
    assert expired.unexpired is False
    assert expired.session_authorized is False

    drifted = current_dynamic_scoped_session_states(
        [row],
        {50: _handoff_event()},
        {"dynamic-dimmer": _handoff_state(event_id=51)},
        now=datetime(2026, 10, 1, 10, 3, 30, tzinfo=timezone.utc),
    )["dynamic-dimmer"]
    assert drifted.handoff_binding_current is False
    assert drifted.session_authorized is False


def test_duplicate_identical_unexpired_scoped_session_is_rejected() -> None:
    first = _authorized()
    with pytest.raises(ValueError, match="already authorized and unexpired"):
        build_dynamic_scoped_session_event(
            _handoff_event(),
            _handoff_state(),
            _session(),
            action="session_authorized",
            recorded_at="2026-10-01T10:03:20+00:00",
            prior_event=first,
        )


def test_clear_after_expiry_closes_session_ledger_without_control_effects() -> None:
    prepared = _authorized()
    cleared = build_dynamic_scoped_session_event(
        _handoff_event(),
        None,
        prepared.session,
        action="session_cleared",
        recorded_at="2026-10-01T10:05:00+00:00",
        prior_event=prepared,
    ).model_copy(update={"event_id": 61})

    assert cleared.session_authorized is False
    assert cleared.session_fingerprint == prepared.session_fingerprint
    assert cleared.commands == prepared.commands
    assert cleared.control_grant_issued is False
    assert cleared.execution_supported is False
    assert cleared.device_mutation_performed is False

    view = build_dynamic_scoped_session_ledger_view(
        [prepared.model_dump(mode="json"), cleared.model_dump(mode="json")],
        {50: _handoff_event()},
        {"dynamic-dimmer": _handoff_state()},
        now=datetime(2026, 10, 1, 10, 5, 1, tzinfo=timezone.utc),
    )
    assert view.event_count == 2
    assert view.authorized_session_count == 0
