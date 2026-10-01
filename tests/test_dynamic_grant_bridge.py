from __future__ import annotations

from datetime import datetime, timezone

import pytest

from iot_discovery.control_sessions import SafeControlProfile
from iot_discovery.dynamic_authority_eligibility import (
    CurrentDynamicAuthorityEligibilityState,
    DynamicAuthorityEligibilityEvent,
)
from iot_discovery.dynamic_executable_profiles import DynamicExecutableProfileRecord
from iot_discovery.dynamic_grant_bridge import (
    build_dynamic_grant_bridge_event,
    build_dynamic_grant_bridge_ledger_view,
    current_dynamic_grant_bridge_states,
    grant_intent_digest,
)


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


def _authority_event(
    *,
    event_id: int = 40,
    evidence: str = "authority-evidence-a",
) -> DynamicAuthorityEligibilityEvent:
    profile = _profile()
    record = _record(profile)
    return DynamicAuthorityEligibilityEvent(
        event_id=event_id,
        recorded_at="2026-10-01T10:02:00+00:00",
        profile_id=profile.profile_id,
        action="eligibility_recorded",
        registration_contract_id=record.registration_contract_id,
        promotion_record_id=record.promotion_record_id,
        candidate_profile_id=record.candidate_profile_id,
        activation_decision_id=record.activation_decision_id,
        registration_activation_evidence_fingerprint=record.activation_evidence_fingerprint,
        registration_evidence_fingerprint="registration-evidence-a",
        activation_event_id=30,
        activation_evidence_fingerprint="activation-evidence-a",
        link_event_id=10,
        transition_event_id=20,
        evidence_fingerprint=evidence,
        profile=profile,
        record=record,
        eligibility_recorded=True,
        metadata_only=True,
        runtime_quarantine_enforced=True,
        grant_issuance_supported=False,
        control_grant_issued=False,
        control_authority_granted=False,
        device_mutation_performed=False,
    )


def _authority_state(
    *,
    event_id: int = 40,
    eligible: bool = True,
    safety_closed: bool = True,
) -> CurrentDynamicAuthorityEligibilityState:
    return CurrentDynamicAuthorityEligibilityState(
        profile_id="dynamic-test",
        event_id=event_id,
        activation_event_id=30,
        current_activation_event_id=30,
        registration_evidence_fingerprint="registration-evidence-a",
        current_registration_evidence_fingerprint="registration-evidence-a",
        current_registration_binding=True,
        current_activation_binding=True,
        current_profile_readiness=True,
        safety_gates_closed=safety_closed,
        eligibility_recorded=eligible,
        metadata_only=True,
        runtime_quarantine_enforced=True,
    )


def _prepared(*, prior=None, recorded_at="2026-10-01T10:03:00+00:00", expires_at="2026-10-01T10:04:00+00:00"):
    return build_dynamic_grant_bridge_event(
        _authority_event(),
        _authority_state(),
        action="bridge_prepared",
        recorded_at=recorded_at,
        expires_at=expires_at,
        ttl_seconds=60,
        prior_event=prior,
    ).model_copy(update={"event_id": 1})


def test_bridge_preparation_is_exact_intent_bound_and_non_authoritative() -> None:
    event = _prepared()
    profile = _profile()

    assert event.bridge_prepared is True
    assert event.device_id == profile.device_id
    assert event.adapter_id == profile.adapter_id
    assert event.operation == profile.operation
    assert event.parameters == profile.target_parameters
    assert event.intent_digest == grant_intent_digest(
        profile.device_id, profile.adapter_id, profile.operation, profile.target_parameters
    )
    assert event.metadata_only is True
    assert event.runtime_quarantine_enforced is True
    assert event.grant_issuance_supported is False
    assert event.control_grant_issued is False
    assert event.control_authority_granted is False
    assert event.device_mutation_performed is False


def test_bridge_preparation_requires_current_eligibility_and_closed_safety() -> None:
    authority = _authority_event()

    with pytest.raises(ValueError, match="current authority-eligibility state"):
        build_dynamic_grant_bridge_event(
            authority,
            None,
            action="bridge_prepared",
            recorded_at="2026-10-01T10:03:00+00:00",
            expires_at="2026-10-01T10:04:00+00:00",
            ttl_seconds=60,
        )

    with pytest.raises(ValueError, match="currently valid authority eligibility"):
        build_dynamic_grant_bridge_event(
            authority,
            _authority_state(eligible=False),
            action="bridge_prepared",
            recorded_at="2026-10-01T10:03:00+00:00",
            expires_at="2026-10-01T10:04:00+00:00",
            ttl_seconds=60,
        )

    with pytest.raises(ValueError, match="safety gates closed"):
        build_dynamic_grant_bridge_event(
            authority,
            _authority_state(safety_closed=False),
            action="bridge_prepared",
            recorded_at="2026-10-01T10:03:00+00:00",
            expires_at="2026-10-01T10:04:00+00:00",
            ttl_seconds=60,
        )


def test_bridge_preparation_ttl_is_bounded_and_must_point_forward() -> None:
    authority = _authority_event()
    state = _authority_state()

    with pytest.raises(ValueError, match="between 5 and 300"):
        build_dynamic_grant_bridge_event(
            authority,
            state,
            action="bridge_prepared",
            recorded_at="2026-10-01T10:03:00+00:00",
            expires_at="2026-10-01T10:03:04+00:00",
            ttl_seconds=4,
        )

    with pytest.raises(ValueError, match="later than its recorded time"):
        build_dynamic_grant_bridge_event(
            authority,
            state,
            action="bridge_prepared",
            recorded_at="2026-10-01T10:03:00+00:00",
            expires_at="2026-10-01T10:02:59+00:00",
            ttl_seconds=60,
        )


def test_duplicate_unexpired_bridge_is_rejected_but_expired_bridge_can_be_reprepared() -> None:
    first = _prepared()

    with pytest.raises(ValueError, match="already prepared and unexpired"):
        build_dynamic_grant_bridge_event(
            _authority_event(),
            _authority_state(),
            action="bridge_prepared",
            recorded_at="2026-10-01T10:03:30+00:00",
            expires_at="2026-10-01T10:04:30+00:00",
            ttl_seconds=60,
            prior_event=first,
        )

    refreshed = build_dynamic_grant_bridge_event(
        _authority_event(),
        _authority_state(),
        action="bridge_prepared",
        recorded_at="2026-10-01T10:04:01+00:00",
        expires_at="2026-10-01T10:05:01+00:00",
        ttl_seconds=60,
        prior_event=first,
    )
    assert refreshed.bridge_prepared is True


def test_current_bridge_fails_closed_on_expiry_or_authority_drift() -> None:
    authority = _authority_event()
    event = _prepared()
    rows = [event.model_dump(mode="json")]

    live = current_dynamic_grant_bridge_states(
        rows,
        {40: authority},
        {"dynamic-test": _authority_state()},
        now=datetime(2026, 10, 1, 10, 3, 30, tzinfo=timezone.utc),
    )["dynamic-test"]
    assert live.bridge_prepared is True
    assert live.unexpired is True

    expired = current_dynamic_grant_bridge_states(
        rows,
        {40: authority},
        {"dynamic-test": _authority_state()},
        now=datetime(2026, 10, 1, 10, 4, 1, tzinfo=timezone.utc),
    )["dynamic-test"]
    assert expired.unexpired is False
    assert expired.bridge_prepared is False

    drifted = current_dynamic_grant_bridge_states(
        rows,
        {40: authority},
        {"dynamic-test": _authority_state(event_id=41)},
        now=datetime(2026, 10, 1, 10, 3, 30, tzinfo=timezone.utc),
    )["dynamic-test"]
    assert drifted.authority_binding_current is False
    assert drifted.bridge_prepared is False


def test_clear_after_expiry_closes_ledger_and_remains_non_authoritative() -> None:
    authority = _authority_event()
    prepared = _prepared()
    cleared = build_dynamic_grant_bridge_event(
        authority,
        None,
        action="bridge_cleared",
        recorded_at="2026-10-01T10:05:00+00:00",
        expires_at=prepared.expires_at,
        ttl_seconds=prepared.ttl_seconds,
        prior_event=prepared,
    ).model_copy(update={"event_id": 2})

    assert cleared.bridge_prepared is False
    assert cleared.expires_at == prepared.expires_at
    assert cleared.intent_digest == prepared.intent_digest
    assert cleared.control_grant_issued is False
    assert cleared.control_authority_granted is False
    assert cleared.device_mutation_performed is False

    view = build_dynamic_grant_bridge_ledger_view(
        [prepared.model_dump(mode="json"), cleared.model_dump(mode="json")],
        {40: authority},
        {"dynamic-test": _authority_state()},
        now=datetime(2026, 10, 1, 10, 5, 1, tzinfo=timezone.utc),
    )
    assert view.event_count == 2
    assert view.prepared_profile_count == 0
    assert view.grant_issuance_supported is False
