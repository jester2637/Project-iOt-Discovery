from __future__ import annotations

import pytest

from iot_discovery.control_sessions import SafeControlProfile
from iot_discovery.dynamic_activation_state import (
    CurrentDynamicActivationState,
    DynamicActivationEvent,
)
from iot_discovery.dynamic_authority_eligibility import (
    build_dynamic_authority_eligibility_event,
    build_dynamic_authority_eligibility_ledger_view,
    current_authority_eligibility_states,
    registration_evidence_fingerprint,
)
from iot_discovery.dynamic_executable_profiles import DynamicExecutableProfileRecord


def _profile(profile_id: str = "dynamic-test") -> SafeControlProfile:
    return SafeControlProfile(
        profile_id=profile_id,
        display_name="Dynamic test profile",
        device_id="device-1",
        adapter_id="kasa-local",
        operation="power.set",
        state_provider_id="kasa-local",
        target_parameters={"on": False},
        expected_ip="192.0.2.10",
        expected_mac="00:11:22:33:44:55",
        expected_model="TEST",
        required_capabilities={"kasa.local", "power.switch"},
        required_state={"power.on": True},
    )


def _record(profile: SafeControlProfile | None = None) -> DynamicExecutableProfileRecord:
    profile = profile or _profile()
    return DynamicExecutableProfileRecord(
        profile_id=profile.profile_id,
        registration_contract_id="registration-1",
        promotion_record_id="promotion-1",
        candidate_profile_id="candidate-1",
        registered_at="2026-10-01T10:00:00+00:00",
        activation_decision_id=7,
        activation_evidence_fingerprint="registration-activation-evidence",
        profile=profile,
        recovery_shape=[{"operation": "power.set", "target": {"on": True}}],
    )


def _activation(
    profile: SafeControlProfile | None = None,
    *,
    event_id: int = 30,
    evidence: str = "activation-evidence-a",
    activation_recorded: bool = True,
) -> DynamicActivationEvent:
    profile = profile or _profile()
    return DynamicActivationEvent(
        event_id=event_id,
        recorded_at="2026-10-01T10:01:00+00:00",
        profile_id=profile.profile_id,
        action="activation_recorded" if activation_recorded else "activation_cleared",
        link_event_id=10,
        link_evidence_fingerprint="link-evidence-a",
        transition_event_id=20,
        evidence_fingerprint=evidence,
        profile=profile,
        arm_recorded=True,
        activation_recorded=activation_recorded,
        runtime_quarantine_enforced=True,
    )


def _activation_state(
    profile_id: str = "dynamic-test",
    *,
    event_id: int = 30,
    active: bool = True,
) -> CurrentDynamicActivationState:
    return CurrentDynamicActivationState(
        profile_id=profile_id,
        event_id=event_id,
        link_event_id=10,
        current_link_event_id=10,
        transition_event_id=20,
        current_transition_event_id=20,
        current_link_binding=True,
        current_transition_binding=True,
        arm_recorded=True,
        activation_recorded=active,
        runtime_quarantine_enforced=True,
    )


def _closed_safety() -> dict[str, bool]:
    return {
        "physical_control_enabled": False,
        "control_scopes_empty": True,
        "operator_broker_enabled": False,
        "operator_lease_active": False,
        "control_credential_configured": False,
        "provider_executor_enabled": False,
    }


def _event():
    record = _record()
    activation = _activation()
    state = _activation_state()
    event = build_dynamic_authority_eligibility_event(
        record,
        activation,
        state,
        action="eligibility_recorded",
        recorded_at="2026-10-01T10:02:00+00:00",
        profile_readiness_current=True,
        **_closed_safety(),
    ).model_copy(update={"event_id": 1})
    return record, activation, state, event


def test_eligibility_is_metadata_only_and_requires_closed_safety() -> None:
    record, activation, state, event = _event()
    assert event.eligibility_recorded is True
    assert event.metadata_only is True
    assert event.runtime_quarantine_enforced is True
    assert event.grant_issuance_supported is False
    assert event.control_grant_issued is False
    assert event.control_authority_granted is False
    assert event.device_mutation_performed is False

    unsafe = _closed_safety()
    unsafe["operator_broker_enabled"] = True
    with pytest.raises(ValueError, match="every physical-control safety gate"):
        build_dynamic_authority_eligibility_event(
            record,
            activation,
            state,
            action="eligibility_recorded",
            recorded_at="2026-10-01T10:02:01+00:00",
            profile_readiness_current=True,
            **unsafe,
        )


def test_eligibility_requires_current_activation_and_profile_readiness() -> None:
    record = _record()
    activation = _activation()

    with pytest.raises(ValueError, match="current activation state"):
        build_dynamic_authority_eligibility_event(
            record,
            activation,
            None,
            action="eligibility_recorded",
            recorded_at="2026-10-01T10:03:00+00:00",
            profile_readiness_current=True,
            **_closed_safety(),
        )

    with pytest.raises(ValueError, match="readiness is not current"):
        build_dynamic_authority_eligibility_event(
            record,
            activation,
            _activation_state(),
            action="eligibility_recorded",
            recorded_at="2026-10-01T10:03:01+00:00",
            profile_readiness_current=False,
            **_closed_safety(),
        )


def test_current_eligibility_fails_closed_on_registration_drift() -> None:
    record, activation, state, event = _event()
    rows = [event.model_dump(mode="json")]
    current = current_authority_eligibility_states(
        rows,
        {record.profile_id: record},
        {int(activation.event_id): activation},
        {record.profile_id: state},
        {record.profile_id: True},
        {record.profile_id: True},
    )[record.profile_id]
    assert current.eligibility_recorded is True
    assert current.current_registration_binding is True

    drifted = record.model_copy(update={"promotion_record_id": "promotion-2"})
    stale = current_authority_eligibility_states(
        rows,
        {record.profile_id: drifted},
        {int(activation.event_id): activation},
        {record.profile_id: state},
        {record.profile_id: True},
        {record.profile_id: True},
    )[record.profile_id]
    assert stale.current_registration_binding is False
    assert stale.eligibility_recorded is False
    assert registration_evidence_fingerprint(drifted) != event.registration_evidence_fingerprint


def test_current_eligibility_fails_closed_on_activation_drift() -> None:
    record, activation, state, event = _event()
    rows = [event.model_dump(mode="json")]

    newer_activation = _activation(event_id=31, evidence="activation-evidence-b")
    newer_state = _activation_state(event_id=31)
    stale = current_authority_eligibility_states(
        rows,
        {record.profile_id: record},
        {31: newer_activation, 30: activation},
        {record.profile_id: newer_state},
        {record.profile_id: True},
        {record.profile_id: True},
    )[record.profile_id]
    assert stale.current_activation_binding is False
    assert stale.eligibility_recorded is False

    cleared_state = _activation_state(event_id=30, active=False)
    cleared = current_authority_eligibility_states(
        rows,
        {record.profile_id: record},
        {30: activation},
        {record.profile_id: cleared_state},
        {record.profile_id: True},
        {record.profile_id: True},
    )[record.profile_id]
    assert cleared.eligibility_recorded is False


def test_readiness_or_safety_drift_invalidates_eligibility_immediately() -> None:
    record, activation, state, event = _event()
    rows = [event.model_dump(mode="json")]

    not_ready = current_authority_eligibility_states(
        rows,
        {record.profile_id: record},
        {30: activation},
        {record.profile_id: state},
        {record.profile_id: False},
        {record.profile_id: True},
    )[record.profile_id]
    assert not_ready.current_profile_readiness is False
    assert not_ready.eligibility_recorded is False

    unsafe = current_authority_eligibility_states(
        rows,
        {record.profile_id: record},
        {30: activation},
        {record.profile_id: state},
        {record.profile_id: True},
        {record.profile_id: False},
    )[record.profile_id]
    assert unsafe.safety_gates_closed is False
    assert unsafe.eligibility_recorded is False


def test_clear_after_drift_remains_non_authoritative_and_ledger_counts_current_only() -> None:
    record, activation, state, event = _event()
    cleared = build_dynamic_authority_eligibility_event(
        record,
        activation,
        None,
        action="eligibility_cleared",
        recorded_at="2026-10-01T10:04:00+00:00",
        profile_readiness_current=False,
        prior_event=event,
        physical_control_enabled=True,
        control_scopes_empty=False,
        operator_broker_enabled=True,
        operator_lease_active=True,
        control_credential_configured=True,
        provider_executor_enabled=True,
    ).model_copy(update={"event_id": 2})
    assert cleared.eligibility_recorded is False
    assert cleared.control_grant_issued is False
    assert cleared.control_authority_granted is False

    view = build_dynamic_authority_eligibility_ledger_view(
        [event.model_dump(mode="json")],
        {record.profile_id: record},
        {30: activation},
        {record.profile_id: state},
        {record.profile_id: True},
        {record.profile_id: True},
    )
    assert view.event_count == 1
    assert view.eligible_profile_count == 1

    cleared_view = build_dynamic_authority_eligibility_ledger_view(
        [event.model_dump(mode="json"), cleared.model_dump(mode="json")],
        {record.profile_id: record},
        {30: activation},
        {record.profile_id: state},
        {record.profile_id: True},
        {record.profile_id: True},
    )
    assert cleared_view.event_count == 2
    assert cleared_view.eligible_profile_count == 0
    assert cleared_view.grant_issuance_supported is False
