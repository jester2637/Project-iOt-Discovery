from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, Field

from .control_sessions import SafeControlProfile
from .dynamic_activation_state import CurrentDynamicActivationState, DynamicActivationEvent
from .dynamic_executable_profiles import DynamicExecutableProfileRecord


AuthorityEligibilityAction = Literal[
    "eligibility_recorded",
    "eligibility_cleared",
]


class DynamicAuthorityEligibilityEvent(BaseModel):
    event_id: int | None = None
    recorded_at: str
    profile_id: str
    action: AuthorityEligibilityAction
    registration_contract_id: str
    promotion_record_id: str
    candidate_profile_id: str
    activation_decision_id: int
    registration_activation_evidence_fingerprint: str
    registration_evidence_fingerprint: str
    activation_event_id: int
    activation_evidence_fingerprint: str
    link_event_id: int
    transition_event_id: int
    evidence_fingerprint: str
    physical_control_enabled: bool = False
    control_scopes_empty: bool = True
    operator_broker_enabled: bool = False
    operator_lease_active: bool = False
    control_credential_configured: bool = False
    provider_executor_enabled: bool = False
    actor: Literal["operator"] = "operator"
    note: str | None = None
    profile: SafeControlProfile
    record: DynamicExecutableProfileRecord
    eligibility_recorded: bool = False
    metadata_only: bool = True
    runtime_quarantine_enforced: bool = True
    grant_issuance_supported: bool = False
    control_grant_issued: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class CurrentDynamicAuthorityEligibilityState(BaseModel):
    profile_id: str
    event_id: int | None = None
    activation_event_id: int | None = None
    current_activation_event_id: int | None = None
    registration_evidence_fingerprint: str | None = None
    current_registration_evidence_fingerprint: str | None = None
    current_registration_binding: bool = False
    current_activation_binding: bool = False
    current_profile_readiness: bool = False
    safety_gates_closed: bool = False
    eligibility_recorded: bool = False
    metadata_only: bool = True
    runtime_quarantine_enforced: bool = True
    grant_issuance_supported: bool = False
    control_grant_issued: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicAuthorityEligibilityLedgerView(BaseModel):
    event_count: int = 0
    eligible_profile_count: int = 0
    events: list[DynamicAuthorityEligibilityEvent] = Field(default_factory=list)
    append_only: bool = True
    metadata_only: bool = True
    runtime_quarantine_enforced: bool = True
    grant_issuance_supported: bool = False
    control_grant_issued: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


def closed_authority_safety(
    *,
    physical_control_enabled: bool,
    control_scopes_empty: bool,
    operator_broker_enabled: bool,
    operator_lease_active: bool,
    control_credential_configured: bool,
    provider_executor_enabled: bool,
) -> bool:
    return not (
        physical_control_enabled
        or not control_scopes_empty
        or operator_broker_enabled
        or operator_lease_active
        or control_credential_configured
        or provider_executor_enabled
    )


def _canonical_profile(profile: SafeControlProfile) -> dict[str, Any]:
    rendered = profile.model_dump(mode="json")
    rendered["required_capabilities"] = sorted(profile.required_capabilities)
    return rendered


def registration_evidence_fingerprint(record: DynamicExecutableProfileRecord) -> str:
    canonical = {
        "profile_id": record.profile_id,
        "registration_contract_id": record.registration_contract_id,
        "promotion_record_id": record.promotion_record_id,
        "candidate_profile_id": record.candidate_profile_id,
        "registered_at": record.registered_at,
        "activation_decision_id": record.activation_decision_id,
        "activation_evidence_fingerprint": record.activation_evidence_fingerprint,
        "profile": _canonical_profile(record.profile),
        "recovery_shape": record.recovery_shape,
    }
    rendered = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def authority_eligibility_evidence_fingerprint(
    record: DynamicExecutableProfileRecord,
    activation_event: DynamicActivationEvent,
    *,
    physical_control_enabled: bool,
    control_scopes_empty: bool,
    operator_broker_enabled: bool,
    operator_lease_active: bool,
    control_credential_configured: bool,
    provider_executor_enabled: bool,
) -> str:
    canonical = {
        "registration_evidence_fingerprint": registration_evidence_fingerprint(record),
        "activation_event_id": activation_event.event_id,
        "activation_evidence_fingerprint": activation_event.evidence_fingerprint,
        "link_event_id": activation_event.link_event_id,
        "transition_event_id": activation_event.transition_event_id,
        "activation_recorded": activation_event.activation_recorded,
        "runtime_quarantine_enforced": activation_event.runtime_quarantine_enforced,
        "physical_control_enabled": physical_control_enabled,
        "control_scopes_empty": control_scopes_empty,
        "operator_broker_enabled": operator_broker_enabled,
        "operator_lease_active": operator_lease_active,
        "control_credential_configured": control_credential_configured,
        "provider_executor_enabled": provider_executor_enabled,
    }
    rendered = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def _prior_bound_to_current(
    prior_event: DynamicAuthorityEligibilityEvent | None,
    record: DynamicExecutableProfileRecord,
    activation_event: DynamicActivationEvent,
) -> bool:
    return bool(
        prior_event is not None
        and prior_event.registration_evidence_fingerprint
        == registration_evidence_fingerprint(record)
        and prior_event.activation_event_id == activation_event.event_id
        and prior_event.activation_evidence_fingerprint == activation_event.evidence_fingerprint
        and prior_event.link_event_id == activation_event.link_event_id
        and prior_event.transition_event_id == activation_event.transition_event_id
    )


def build_dynamic_authority_eligibility_event(
    record: DynamicExecutableProfileRecord,
    activation_event: DynamicActivationEvent,
    activation_state: CurrentDynamicActivationState | None,
    *,
    action: AuthorityEligibilityAction,
    recorded_at: str,
    profile_readiness_current: bool,
    physical_control_enabled: bool,
    control_scopes_empty: bool,
    operator_broker_enabled: bool,
    operator_lease_active: bool,
    control_credential_configured: bool,
    provider_executor_enabled: bool,
    prior_event: DynamicAuthorityEligibilityEvent | None = None,
    note: str | None = None,
) -> DynamicAuthorityEligibilityEvent:
    if activation_event.event_id is None:
        raise ValueError("Authority eligibility requires persisted activation evidence.")
    if activation_event.profile_id != record.profile_id:
        raise ValueError("Activation evidence belongs to a different dynamic profile.")
    if _canonical_profile(activation_event.profile) != _canonical_profile(record.profile):
        raise ValueError("Activation evidence profile no longer matches the registered dynamic profile.")
    if prior_event is not None and prior_event.profile_id != record.profile_id:
        raise ValueError("Prior authority-eligibility metadata belongs to a different profile.")

    forward = action == "eligibility_recorded"
    if forward:
        if activation_state is None:
            raise ValueError("Authority eligibility requires current activation state.")
        if activation_state.profile_id != record.profile_id:
            raise ValueError("Current activation state belongs to a different profile.")
        if activation_state.event_id != activation_event.event_id:
            raise ValueError("Activation evidence is stale for the current activation state.")
        if not activation_state.current_link_binding or not activation_state.current_transition_binding:
            raise ValueError("Authority eligibility requires current link and transition evidence.")
        if not activation_state.activation_recorded or not activation_event.activation_recorded:
            raise ValueError("Authority eligibility requires current activation metadata.")
        if not activation_state.runtime_quarantine_enforced or not activation_event.runtime_quarantine_enforced:
            raise ValueError("Runtime quarantine must remain enforced for authority eligibility.")
        if not profile_readiness_current:
            raise ValueError("Dynamic executable-profile readiness is not current.")
        if not closed_authority_safety(
            physical_control_enabled=physical_control_enabled,
            control_scopes_empty=control_scopes_empty,
            operator_broker_enabled=operator_broker_enabled,
            operator_lease_active=operator_lease_active,
            control_credential_configured=control_credential_configured,
            provider_executor_enabled=provider_executor_enabled,
        ):
            raise ValueError("Authority eligibility requires every physical-control safety gate to remain closed.")
        if _prior_bound_to_current(prior_event, record, activation_event) and bool(
            prior_event and prior_event.eligibility_recorded
        ):
            raise ValueError("Authority eligibility metadata is already current.")
    else:
        if prior_event is None or not prior_event.eligibility_recorded:
            raise ValueError("No authority-eligibility metadata exists to clear.")

    registration_fingerprint = registration_evidence_fingerprint(record)
    evidence_fingerprint = authority_eligibility_evidence_fingerprint(
        record,
        activation_event,
        physical_control_enabled=physical_control_enabled,
        control_scopes_empty=control_scopes_empty,
        operator_broker_enabled=operator_broker_enabled,
        operator_lease_active=operator_lease_active,
        control_credential_configured=control_credential_configured,
        provider_executor_enabled=provider_executor_enabled,
    )
    return DynamicAuthorityEligibilityEvent(
        recorded_at=recorded_at,
        profile_id=record.profile_id,
        action=action,
        registration_contract_id=record.registration_contract_id,
        promotion_record_id=record.promotion_record_id,
        candidate_profile_id=record.candidate_profile_id,
        activation_decision_id=record.activation_decision_id,
        registration_activation_evidence_fingerprint=record.activation_evidence_fingerprint,
        registration_evidence_fingerprint=registration_fingerprint,
        activation_event_id=int(activation_event.event_id),
        activation_evidence_fingerprint=activation_event.evidence_fingerprint,
        link_event_id=activation_event.link_event_id,
        transition_event_id=activation_event.transition_event_id,
        evidence_fingerprint=evidence_fingerprint,
        physical_control_enabled=physical_control_enabled,
        control_scopes_empty=control_scopes_empty,
        operator_broker_enabled=operator_broker_enabled,
        operator_lease_active=operator_lease_active,
        control_credential_configured=control_credential_configured,
        provider_executor_enabled=provider_executor_enabled,
        note=note,
        profile=record.profile.model_copy(deep=True),
        record=record.model_copy(deep=True),
        eligibility_recorded=(action == "eligibility_recorded"),
    )


def latest_authority_eligibility_events(
    events: list[dict[str, Any]],
) -> dict[str, DynamicAuthorityEligibilityEvent]:
    latest: dict[str, DynamicAuthorityEligibilityEvent] = {}
    ordered = sorted(
        (DynamicAuthorityEligibilityEvent.model_validate(item) for item in events),
        key=lambda item: int(item.event_id or 0),
        reverse=True,
    )
    for event in ordered:
        latest.setdefault(event.profile_id, event)
    return latest


def current_authority_eligibility_states(
    events: list[dict[str, Any]],
    records: dict[str, DynamicExecutableProfileRecord],
    activation_events: dict[int, DynamicActivationEvent],
    activation_states: dict[str, CurrentDynamicActivationState],
    profile_readiness_current: dict[str, bool],
    safety_gates_closed: dict[str, bool],
) -> dict[str, CurrentDynamicAuthorityEligibilityState]:
    rendered: dict[str, CurrentDynamicAuthorityEligibilityState] = {}
    for profile_id, event in latest_authority_eligibility_events(events).items():
        record = records.get(profile_id)
        activation_event = activation_events.get(event.activation_event_id)
        activation_state = activation_states.get(profile_id)
        current_registration_fingerprint = (
            registration_evidence_fingerprint(record) if record is not None else None
        )
        registration_binding = bool(
            record is not None
            and record.registration_contract_id == event.registration_contract_id
            and record.promotion_record_id == event.promotion_record_id
            and record.candidate_profile_id == event.candidate_profile_id
            and record.activation_decision_id == event.activation_decision_id
            and record.activation_evidence_fingerprint
            == event.registration_activation_evidence_fingerprint
            and current_registration_fingerprint == event.registration_evidence_fingerprint
        )
        activation_binding = bool(
            activation_event is not None
            and activation_state is not None
            and activation_state.event_id == event.activation_event_id
            and activation_state.activation_recorded
            and activation_state.current_link_binding
            and activation_state.current_transition_binding
            and activation_state.runtime_quarantine_enforced
            and activation_event.activation_recorded
            and activation_event.runtime_quarantine_enforced
            and activation_event.evidence_fingerprint == event.activation_evidence_fingerprint
            and activation_event.link_event_id == event.link_event_id
            and activation_event.transition_event_id == event.transition_event_id
        )
        readiness_current = bool(profile_readiness_current.get(profile_id, False))
        safety_closed = bool(safety_gates_closed.get(profile_id, False))
        current = bool(
            event.eligibility_recorded
            and registration_binding
            and activation_binding
            and readiness_current
            and safety_closed
        )
        rendered[profile_id] = CurrentDynamicAuthorityEligibilityState(
            profile_id=profile_id,
            event_id=event.event_id,
            activation_event_id=event.activation_event_id,
            current_activation_event_id=(
                activation_state.event_id if activation_state is not None else None
            ),
            registration_evidence_fingerprint=event.registration_evidence_fingerprint,
            current_registration_evidence_fingerprint=current_registration_fingerprint,
            current_registration_binding=registration_binding,
            current_activation_binding=activation_binding,
            current_profile_readiness=readiness_current,
            safety_gates_closed=safety_closed,
            eligibility_recorded=current,
        )
    return rendered


def build_dynamic_authority_eligibility_ledger_view(
    events: list[dict[str, Any]],
    records: dict[str, DynamicExecutableProfileRecord],
    activation_events: dict[int, DynamicActivationEvent],
    activation_states: dict[str, CurrentDynamicActivationState],
    profile_readiness_current: dict[str, bool],
    safety_gates_closed: dict[str, bool],
) -> DynamicAuthorityEligibilityLedgerView:
    rendered_events = [DynamicAuthorityEligibilityEvent.model_validate(item) for item in events]
    rendered_events.sort(key=lambda item: int(item.event_id or 0), reverse=True)
    current = current_authority_eligibility_states(
        events,
        records,
        activation_events,
        activation_states,
        profile_readiness_current,
        safety_gates_closed,
    )
    return DynamicAuthorityEligibilityLedgerView(
        event_count=len(rendered_events),
        eligible_profile_count=sum(item.eligibility_recorded for item in current.values()),
        events=rendered_events,
    )
