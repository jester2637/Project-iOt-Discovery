from __future__ import annotations

from datetime import datetime, timezone

import pytest

from iot_discovery.dynamic_execution_admission import (
    build_dynamic_execution_admission_event,
    build_dynamic_execution_admission_ledger_view,
    current_dynamic_execution_admission_states,
    evaluate_dynamic_execution_admission,
)
from iot_discovery.dynamic_grant_bridge import grant_intent_digest
from iot_discovery.dynamic_scoped_grant import (
    CurrentDynamicScopedGrantState,
    DynamicScopedGrantEvent,
    DynamicScopedGrantTokenStore,
)


def _grant_event(*, token_digest: str = "a" * 64) -> DynamicScopedGrantEvent:
    intent = grant_intent_digest(
        "device-1",
        "kasa-local",
        "power.set",
        {"on": False},
    )
    return DynamicScopedGrantEvent(
        event_id=70,
        recorded_at="2026-10-01T12:05:10+00:00",
        profile_id="dynamic-test",
        action="grant_issued",
        scoped_session_event_id=60,
        scoped_session_evidence_fingerprint="session-evidence",
        handoff_event_id=50,
        grant_bridge_event_id=40,
        authority_eligibility_event_id=30,
        registration_evidence_fingerprint="registration-evidence",
        activation_event_id=20,
        link_event_id=10,
        transition_event_id=15,
        session_fingerprint="session-fingerprint",
        device_id="device-1",
        adapter_id="kasa-local",
        command_purpose="target",
        operation="power.set",
        parameters={"on": False},
        intent_digest=intent,
        token_digest=token_digest,
        expires_at="2026-10-01T12:05:40Z",
        evidence_fingerprint="grant-evidence",
        grant_issued=True,
    )


def _grant_state(event: DynamicScopedGrantEvent | None = None, *, active: bool = True) -> CurrentDynamicScopedGrantState:
    event = event or _grant_event()
    return CurrentDynamicScopedGrantState(
        profile_id=event.profile_id,
        event_id=event.event_id,
        scoped_session_event_id=event.scoped_session_event_id,
        current_scoped_session_event_id=event.scoped_session_event_id,
        session_binding_current=active,
        token_live_in_process=active,
        unexpired=active,
        expires_at=event.expires_at,
        grant_active=active,
    )


def test_execution_admission_exact_target_is_ready_and_receipt_is_non_authoritative() -> None:
    grant = _grant_event()
    assessment = evaluate_dynamic_execution_admission(
        grant,
        _grant_state(grant),
        operation="power.set",
        parameters={"on": False},
    )
    assert assessment.redemption_ready is True
    assert assessment.exact_target_match is True
    assert assessment.token_live_in_process is True

    event = build_dynamic_execution_admission_event(
        grant,
        _grant_state(grant),
        operation="power.set",
        parameters={"on": False},
        recorded_at="2026-10-01T12:05:20+00:00",
        token_digest=grant.token_digest,
        token_consumed=True,
    ).model_copy(update={"event_id": 80})

    assert event.grant_token_consumed is True
    assert event.token_replay_blocked is True
    assert event.raw_token_persisted is False
    assert event.read_only_decision is True
    assert event.execution_supported is False
    assert event.provider_write_allowed is False
    assert event.provider_write_performed is False
    assert event.execution_authority_available is False
    assert event.control_authority_granted is False
    assert event.device_mutation_performed is False


def test_execution_admission_rejects_command_mismatch_and_inactive_grant() -> None:
    grant = _grant_event()
    wrong = evaluate_dynamic_execution_admission(
        grant,
        _grant_state(grant),
        operation="power.set",
        parameters={"on": True},
    )
    assert wrong.redemption_ready is False
    assert wrong.exact_target_match is False

    inactive = evaluate_dynamic_execution_admission(
        grant,
        _grant_state(grant, active=False),
        operation="power.set",
        parameters={"on": False},
    )
    assert inactive.redemption_ready is False
    assert inactive.grant_current is False


def test_execution_admission_builder_requires_matching_consumed_token() -> None:
    grant = _grant_event()
    state = _grant_state(grant)

    with pytest.raises(ValueError, match="token digest"):
        build_dynamic_execution_admission_event(
            grant,
            state,
            operation="power.set",
            parameters={"on": False},
            recorded_at="2026-10-01T12:05:20+00:00",
            token_digest="b" * 64,
            token_consumed=True,
        )

    with pytest.raises(ValueError, match="successful single-use grant consumption"):
        build_dynamic_execution_admission_event(
            grant,
            state,
            operation="power.set",
            parameters={"on": False},
            recorded_at="2026-10-01T12:05:20+00:00",
            token_digest=grant.token_digest,
            token_consumed=False,
        )


def test_execution_admission_rejects_expired_recording_time() -> None:
    grant = _grant_event()
    with pytest.raises(ValueError, match="expired before execution admission"):
        build_dynamic_execution_admission_event(
            grant,
            _grant_state(grant),
            operation="power.set",
            parameters={"on": False},
            recorded_at="2026-10-01T12:05:41+00:00",
            token_digest=grant.token_digest,
            token_consumed=True,
        )


def test_single_use_token_consumption_blocks_replay_before_any_execution() -> None:
    now = datetime(2026, 10, 1, 12, 5, 20, tzinfo=timezone.utc).timestamp()
    store = DynamicScopedGrantTokenStore(clock=lambda: now)
    grant = _grant_event()
    token, digest = store.issue(
        profile_id=grant.profile_id,
        scoped_session_event_id=grant.scoped_session_event_id,
        intent_digest=grant.intent_digest,
        expires_at=grant.expires_at,
    )

    assert digest in store.live_digests()
    assert store.consume(
        token,
        profile_id=grant.profile_id,
        scoped_session_event_id=grant.scoped_session_event_id,
        intent_digest=grant.intent_digest,
    ) is True
    assert digest not in store.live_digests()
    assert store.consume(
        token,
        profile_id=grant.profile_id,
        scoped_session_event_id=grant.scoped_session_event_id,
        intent_digest=grant.intent_digest,
    ) is False


def test_execution_admission_ledger_is_receipt_only_not_live_authority() -> None:
    grant = _grant_event()
    event = build_dynamic_execution_admission_event(
        grant,
        _grant_state(grant),
        operation="power.set",
        parameters={"on": False},
        recorded_at="2026-10-01T12:05:20+00:00",
        token_digest=grant.token_digest,
        token_consumed=True,
    ).model_copy(update={"event_id": 80})
    row = event.model_dump(mode="json")

    states = current_dynamic_execution_admission_states([row])
    state = states["dynamic-test"]
    assert state.decision_recorded is True
    assert state.execution_supported is False
    assert state.provider_write_allowed is False
    assert state.device_mutation_performed is False

    view = build_dynamic_execution_admission_ledger_view([row])
    assert view.event_count == 1
    assert view.admitted_count == 1
    assert view.one_receipt_per_grant is True
    assert view.execution_authority_available is False
    assert view.device_mutation_performed is False
