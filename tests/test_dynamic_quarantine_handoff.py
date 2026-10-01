from __future__ import annotations

from datetime import datetime, timezone

import pytest

from iot_discovery.control_sessions import SafeControlProfile
from iot_discovery.dynamic_grant_bridge import (
    CurrentDynamicGrantBridgeState,
    DynamicGrantBridgeEvent,
    grant_intent_digest,
)
from iot_discovery.dynamic_quarantine_handoff import (
    build_dynamic_quarantine_handoff_event,
    build_dynamic_quarantine_handoff_ledger_view,
    current_dynamic_quarantine_handoff_states,
    evaluate_dynamic_quarantine_handoff_admission,
    quarantine_handoff_scope_digest,
    required_handoff_operations,
)


def _profile() -> SafeControlProfile:
    return SafeControlProfile(
        profile_id="dynamic-test",
        display_name="Dynamic dimmer test profile",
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


def _bridge_event(
    *,
    event_id: int = 50,
    evidence: str = "bridge-evidence-a",
    expires_at: str = "2026-10-01T10:05:00+00:00",
) -> DynamicGrantBridgeEvent:
    profile = _profile()
    intent = grant_intent_digest(
        profile.device_id,
        profile.adapter_id,
        profile.operation,
        profile.target_parameters,
    )
    return DynamicGrantBridgeEvent(
        event_id=event_id,
        recorded_at="2026-10-01T10:04:00+00:00",
        profile_id=profile.profile_id,
        action="bridge_prepared",
        authority_eligibility_event_id=40,
        authority_eligibility_evidence_fingerprint="authority-evidence-a",
        registration_evidence_fingerprint="registration-evidence-a",
        activation_event_id=30,
        link_event_id=10,
        transition_event_id=20,
        device_id=profile.device_id,
        adapter_id=profile.adapter_id,
        operation=profile.operation,
        parameters=profile.target_parameters,
        intent_digest=intent,
        expires_at=expires_at,
        ttl_seconds=60,
        evidence_fingerprint=evidence,
        profile=profile,
        bridge_prepared=True,
        metadata_only=True,
        runtime_quarantine_enforced=True,
        grant_issuance_supported=False,
        control_grant_issued=False,
        control_authority_granted=False,
        device_mutation_performed=False,
    )


def _bridge_state(
    *,
    event_id: int = 50,
    prepared: bool = True,
    authority_current: bool = True,
    intent_current: bool = True,
    unexpired: bool = True,
) -> CurrentDynamicGrantBridgeState:
    return CurrentDynamicGrantBridgeState(
        profile_id="dynamic-test",
        event_id=event_id,
        authority_eligibility_event_id=40,
        current_authority_eligibility_event_id=40,
        authority_binding_current=authority_current,
        intent_binding_current=intent_current,
        unexpired=unexpired,
        expires_at="2026-10-01T10:05:00+00:00",
        bridge_prepared=prepared,
        metadata_only=True,
        runtime_quarantine_enforced=True,
    )


def _authorized():
    return build_dynamic_quarantine_handoff_event(
        _bridge_event(),
        _bridge_state(),
        action="handoff_authorized",
        recorded_at="2026-10-01T10:04:10+00:00",
    ).model_copy(update={"event_id": 60})


def test_handoff_seals_exact_target_and_recovery_scope_without_authority() -> None:
    profile = _profile()
    event = _authorized()

    assert event.handoff_authorized is True
    assert event.device_id == profile.device_id
    assert event.adapter_id == profile.adapter_id
    assert event.operations == ["light.set_brightness", "power.set"]
    assert event.operations == required_handoff_operations(profile)
    assert event.scope_digest == quarantine_handoff_scope_digest(profile)
    assert event.expires_at == _bridge_event().expires_at
    assert event.metadata_only is True
    assert event.exact_scope_required is True
    assert event.generic_control_policy_reuse_allowed is False
    assert event.dedicated_scoped_authorization_required is True
    assert event.runtime_link_preservation_supported is False
    assert event.grant_issuance_supported is False
    assert event.control_grant_issued is False
    assert event.control_authority_granted is False
    assert event.device_mutation_performed is False


def test_handoff_requires_current_unexpired_bridge_and_bindings() -> None:
    bridge = _bridge_event()

    with pytest.raises(ValueError, match="current grant-bridge state"):
        build_dynamic_quarantine_handoff_event(
            bridge,
            None,
            action="handoff_authorized",
            recorded_at="2026-10-01T10:04:10+00:00",
        )

    with pytest.raises(ValueError, match="unexpired current grant bridge"):
        build_dynamic_quarantine_handoff_event(
            bridge,
            _bridge_state(prepared=False, unexpired=False),
            action="handoff_authorized",
            recorded_at="2026-10-01T10:04:10+00:00",
        )

    with pytest.raises(ValueError, match="current authority and intent bindings"):
        build_dynamic_quarantine_handoff_event(
            bridge,
            _bridge_state(authority_current=False),
            action="handoff_authorized",
            recorded_at="2026-10-01T10:04:10+00:00",
        )


def test_duplicate_unexpired_handoff_is_rejected() -> None:
    first = _authorized()
    with pytest.raises(ValueError, match="already authorized and unexpired"):
        build_dynamic_quarantine_handoff_event(
            _bridge_event(),
            _bridge_state(),
            action="handoff_authorized",
            recorded_at="2026-10-01T10:04:20+00:00",
            prior_event=first,
        )


def test_current_handoff_fails_closed_on_expiry_or_bridge_drift() -> None:
    bridge = _bridge_event()
    event = _authorized()
    rows = [event.model_dump(mode="json")]

    live = current_dynamic_quarantine_handoff_states(
        rows,
        {50: bridge},
        {"dynamic-test": _bridge_state()},
        now=datetime(2026, 10, 1, 10, 4, 30, tzinfo=timezone.utc),
    )["dynamic-test"]
    assert live.handoff_authorized is True
    assert live.bridge_binding_current is True
    assert live.scope_binding_current is True

    expired = current_dynamic_quarantine_handoff_states(
        rows,
        {50: bridge},
        {"dynamic-test": _bridge_state()},
        now=datetime(2026, 10, 1, 10, 5, 1, tzinfo=timezone.utc),
    )["dynamic-test"]
    assert expired.unexpired is False
    assert expired.handoff_authorized is False

    drifted = current_dynamic_quarantine_handoff_states(
        rows,
        {50: bridge},
        {"dynamic-test": _bridge_state(event_id=51)},
        now=datetime(2026, 10, 1, 10, 4, 30, tzinfo=timezone.utc),
    )["dynamic-test"]
    assert drifted.bridge_binding_current is False
    assert drifted.handoff_authorized is False


def test_admission_requires_exact_sealed_scope_and_current_handoff() -> None:
    event = _authorized()
    state = current_dynamic_quarantine_handoff_states(
        [event.model_dump(mode="json")],
        {50: _bridge_event()},
        {"dynamic-test": _bridge_state()},
        now=datetime(2026, 10, 1, 10, 4, 30, tzinfo=timezone.utc),
    )["dynamic-test"]

    accepted = evaluate_dynamic_quarantine_handoff_admission(
        event,
        state,
        requested_device_id=event.device_id,
        requested_adapter_id=event.adapter_id,
        requested_operations=set(event.operations),
        requested_intent_digest=event.intent_digest,
    )
    assert accepted.admission_ready is True
    assert accepted.exact_scope_match is True
    assert accepted.grant_issuance_supported is False

    rejected = evaluate_dynamic_quarantine_handoff_admission(
        event,
        state,
        requested_device_id=event.device_id,
        requested_adapter_id=event.adapter_id,
        requested_operations={event.profile.operation},
        requested_intent_digest=event.intent_digest,
    )
    assert rejected.admission_ready is False
    assert rejected.exact_scope_match is False
    assert rejected.blockers


def test_clear_after_expiry_closes_ledger_and_remains_metadata_only() -> None:
    bridge = _bridge_event()
    authorized = _authorized()
    cleared = build_dynamic_quarantine_handoff_event(
        bridge,
        None,
        action="handoff_cleared",
        recorded_at="2026-10-01T10:06:00+00:00",
        prior_event=authorized,
    ).model_copy(update={"event_id": 61})

    assert cleared.handoff_authorized is False
    assert cleared.scope_digest == authorized.scope_digest
    assert cleared.control_grant_issued is False
    assert cleared.control_authority_granted is False
    assert cleared.device_mutation_performed is False

    view = build_dynamic_quarantine_handoff_ledger_view(
        [authorized.model_dump(mode="json"), cleared.model_dump(mode="json")],
        {50: bridge},
        {"dynamic-test": _bridge_state()},
        now=datetime(2026, 10, 1, 10, 6, 1, tzinfo=timezone.utc),
    )
    assert view.event_count == 2
    assert view.authorized_profile_count == 0
    assert view.generic_control_policy_reuse_allowed is False
    assert view.runtime_link_preservation_supported is False
