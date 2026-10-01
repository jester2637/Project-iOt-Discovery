from __future__ import annotations

import pytest

from iot_discovery.dynamic_execution_admission import DynamicExecutionAdmissionEvent
from iot_discovery.dynamic_grant_bridge import grant_intent_digest
from iot_discovery.dynamic_provider_write_authorization import (
    build_dynamic_provider_write_authorization,
    build_dynamic_provider_write_authorization_event,
    build_dynamic_provider_write_authorization_ledger_view,
    current_dynamic_provider_write_authorization_states,
    evaluate_dynamic_provider_write_authorization,
)


def _admission_event(*, event_id: int = 80) -> DynamicExecutionAdmissionEvent:
    parameters = {"on": False}
    return DynamicExecutionAdmissionEvent(
        event_id=event_id,
        recorded_at="2026-10-01T13:30:00+00:00",
        profile_id="dynamic-test",
        scoped_grant_event_id=70,
        scoped_grant_evidence_fingerprint="grant-evidence",
        scoped_session_event_id=60,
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
        operation="power.set",
        parameters=parameters,
        intent_digest=grant_intent_digest(
            "device-1", "kasa-local", "power.set", parameters
        ),
        token_digest="a" * 64,
        grant_expires_at="2026-10-01T13:30:30Z",
        evidence_fingerprint="admission-evidence",
    )


def _authorization(event: DynamicExecutionAdmissionEvent | None = None):
    event = event or _admission_event()
    return build_dynamic_provider_write_authorization(
        event,
        operation="power.set",
        parameters={"on": False},
        provider_executor_implemented=True,
    )


def _prepared_event(*, event_id: int = 90):
    admission = _admission_event()
    authorization = _authorization(admission)
    return build_dynamic_provider_write_authorization_event(
        admission,
        authorization,
        action="provider_authorization_prepared",
        recorded_at="2026-10-01T13:30:05+00:00",
    ).model_copy(update={"event_id": event_id})


def test_provider_authorization_binds_exact_v20_receipt_without_execution() -> None:
    authorization = _authorization()

    assert authorization.authorization_prepared is True
    assert authorization.exact_binding is True
    assert authorization.provider_executor_implemented is True
    assert authorization.historical_receipt_only is True
    assert authorization.generic_control_policy_reuse_allowed is False
    assert authorization.legacy_control_authorization_accepted is False
    assert authorization.dedicated_dynamic_authorization_required is True
    assert authorization.provider_gate_bypass_allowed is False
    assert authorization.provider_write_allowed is False
    assert authorization.execution_supported is False
    assert authorization.control_authority_granted is False
    assert authorization.provider_write_performed is False
    assert authorization.device_mutation_performed is False


def test_provider_authorization_assessment_requires_exact_command_and_executor() -> None:
    admission = _admission_event()

    good = evaluate_dynamic_provider_write_authorization(
        admission,
        operation="power.set",
        parameters={"on": False},
        provider_executor_implemented=True,
    )
    assert good.preparation_ready is True
    assert good.exact_receipt_match is True

    wrong = evaluate_dynamic_provider_write_authorization(
        admission,
        operation="power.set",
        parameters={"on": True},
        provider_executor_implemented=True,
    )
    assert wrong.preparation_ready is False
    assert wrong.exact_receipt_match is False

    missing = evaluate_dynamic_provider_write_authorization(
        admission,
        operation="power.set",
        parameters={"on": False},
        provider_executor_implemented=False,
    )
    assert missing.preparation_ready is False
    assert missing.provider_executor_implemented is False


def test_provider_authorization_rejects_v20_receipt_with_authority_effects() -> None:
    admission = _admission_event().model_copy(update={"provider_write_allowed": True})
    with pytest.raises(ValueError, match="unexpectedly carries provider-write authority"):
        _authorization(admission)


def test_provider_authorization_event_is_metadata_only_and_not_replayable_authority() -> None:
    event = _prepared_event()

    assert event.authorization_prepared is True
    assert event.execution_admission_event_id == 80
    assert event.historical_receipt_only is True
    assert event.generic_control_policy_reuse_allowed is False
    assert event.legacy_control_authorization_accepted is False
    assert event.provider_gate_bypass_allowed is False
    assert event.provider_write_allowed is False
    assert event.execution_supported is False
    assert event.provider_write_performed is False
    assert event.device_mutation_performed is False


def test_duplicate_prepared_provider_authorization_is_rejected() -> None:
    admission = _admission_event()
    authorization = _authorization(admission)
    prior = _prepared_event()

    with pytest.raises(ValueError, match="already prepared"):
        build_dynamic_provider_write_authorization_event(
            admission,
            authorization,
            action="provider_authorization_prepared",
            recorded_at="2026-10-01T13:30:10+00:00",
            prior_event=prior,
        )


def test_clear_closes_provider_authorization_ledger_without_write_effects() -> None:
    admission = _admission_event()
    authorization = _authorization(admission)
    prepared = _prepared_event()
    cleared = build_dynamic_provider_write_authorization_event(
        admission,
        authorization,
        action="provider_authorization_cleared",
        recorded_at="2026-10-01T13:31:00+00:00",
        prior_event=prepared,
    ).model_copy(update={"event_id": 91})

    assert cleared.authorization_prepared is False
    assert cleared.provider_write_allowed is False
    assert cleared.provider_write_performed is False
    assert cleared.device_mutation_performed is False

    rows = [
        prepared.model_dump(mode="json"),
        cleared.model_dump(mode="json"),
    ]
    state = current_dynamic_provider_write_authorization_states(rows)["dynamic-test"]
    assert state.authorization_prepared is False

    view = build_dynamic_provider_write_authorization_ledger_view(rows)
    assert view.event_count == 2
    assert view.prepared_count == 0
