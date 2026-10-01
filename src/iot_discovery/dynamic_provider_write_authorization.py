from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, Field

from .dynamic_execution_admission import DynamicExecutionAdmissionEvent
from .dynamic_grant_bridge import grant_intent_digest


ProviderWriteAuthorizationAction = Literal[
    "provider_authorization_prepared",
    "provider_authorization_cleared",
]


class DynamicProviderWriteAuthorization(BaseModel):
    profile_id: str
    execution_admission_event_id: int
    execution_admission_evidence_fingerprint: str
    scoped_grant_event_id: int
    scoped_session_event_id: int
    device_id: str
    adapter_id: str
    operation: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    intent_digest: str
    provider_executor_implemented: bool = False
    exact_binding: bool = False
    authorization_prepared: bool = False
    historical_receipt_only: bool = True
    generic_control_policy_reuse_allowed: bool = False
    legacy_control_authorization_accepted: bool = False
    dedicated_dynamic_authorization_required: bool = True
    provider_gate_bypass_allowed: bool = False
    provider_write_allowed: bool = False
    execution_supported: bool = False
    execution_authority_available: bool = False
    control_authority_granted: bool = False
    provider_write_performed: bool = False
    device_mutation_performed: bool = False


class DynamicProviderWriteAuthorizationEvent(BaseModel):
    event_id: int | None = None
    recorded_at: str
    profile_id: str
    action: ProviderWriteAuthorizationAction
    execution_admission_event_id: int
    execution_admission_evidence_fingerprint: str
    scoped_grant_event_id: int
    scoped_session_event_id: int
    handoff_event_id: int
    grant_bridge_event_id: int
    authority_eligibility_event_id: int
    registration_evidence_fingerprint: str
    activation_event_id: int
    link_event_id: int
    transition_event_id: int
    session_fingerprint: str
    device_id: str
    adapter_id: str
    operation: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    intent_digest: str
    authorization_fingerprint: str
    evidence_fingerprint: str
    actor: Literal["operator"] = "operator"
    note: str | None = None
    authorization_prepared: bool = False
    historical_receipt_only: bool = True
    generic_control_policy_reuse_allowed: bool = False
    legacy_control_authorization_accepted: bool = False
    dedicated_dynamic_authorization_required: bool = True
    provider_gate_bypass_allowed: bool = False
    provider_write_allowed: bool = False
    execution_supported: bool = False
    execution_authority_available: bool = False
    control_authority_granted: bool = False
    provider_write_performed: bool = False
    device_mutation_performed: bool = False


class CurrentDynamicProviderWriteAuthorizationState(BaseModel):
    profile_id: str
    event_id: int | None = None
    execution_admission_event_id: int | None = None
    authorization_prepared: bool = False
    historical_receipt_only: bool = True
    generic_control_policy_reuse_allowed: bool = False
    legacy_control_authorization_accepted: bool = False
    dedicated_dynamic_authorization_required: bool = True
    provider_gate_bypass_allowed: bool = False
    provider_write_allowed: bool = False
    execution_supported: bool = False
    execution_authority_available: bool = False
    control_authority_granted: bool = False
    provider_write_performed: bool = False
    device_mutation_performed: bool = False


class DynamicProviderWriteAuthorizationAssessment(BaseModel):
    profile_id: str
    execution_admission_event_id: int | None = None
    requested_operation: str
    requested_parameters: dict[str, Any] = Field(default_factory=dict)
    requested_intent_digest: str
    exact_receipt_match: bool = False
    provider_executor_implemented: bool = False
    preparation_ready: bool = False
    blockers: list[str] = Field(default_factory=list)
    read_only_assessment: bool = True
    provider_write_allowed: bool = False
    execution_supported: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicProviderWriteAuthorizationLedgerView(BaseModel):
    event_count: int = 0
    prepared_count: int = 0
    events: list[DynamicProviderWriteAuthorizationEvent] = Field(default_factory=list)
    append_only: bool = True
    historical_receipt_only: bool = True
    generic_control_policy_reuse_allowed: bool = False
    legacy_control_authorization_accepted: bool = False
    dedicated_dynamic_authorization_required: bool = True
    provider_gate_bypass_allowed: bool = False
    provider_write_allowed: bool = False
    execution_supported: bool = False
    execution_authority_available: bool = False
    control_authority_granted: bool = False
    provider_write_performed: bool = False
    device_mutation_performed: bool = False


def provider_write_authorization_fingerprint(
    admission_event: DynamicExecutionAdmissionEvent,
) -> str:
    canonical = {
        "profile_id": admission_event.profile_id,
        "execution_admission_event_id": admission_event.event_id,
        "execution_admission_evidence_fingerprint": admission_event.evidence_fingerprint,
        "scoped_grant_event_id": admission_event.scoped_grant_event_id,
        "scoped_session_event_id": admission_event.scoped_session_event_id,
        "device_id": admission_event.device_id,
        "adapter_id": admission_event.adapter_id,
        "operation": admission_event.operation,
        "parameters": admission_event.parameters,
        "intent_digest": admission_event.intent_digest,
        "historical_receipt_only": True,
        "generic_control_policy_reuse_allowed": False,
        "legacy_control_authorization_accepted": False,
        "dedicated_dynamic_authorization_required": True,
        "provider_gate_bypass_allowed": False,
    }
    rendered = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def provider_write_event_evidence_fingerprint(
    admission_event: DynamicExecutionAdmissionEvent,
    authorization_fingerprint: str,
    *,
    recorded_at: str,
) -> str:
    canonical = {
        "authorization_fingerprint": authorization_fingerprint,
        "execution_admission_event_id": admission_event.event_id,
        "execution_admission_evidence_fingerprint": admission_event.evidence_fingerprint,
        "recorded_at": recorded_at,
        "provider_write_allowed": False,
        "execution_supported": False,
    }
    rendered = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def evaluate_dynamic_provider_write_authorization(
    admission_event: DynamicExecutionAdmissionEvent,
    *,
    operation: str,
    parameters: dict[str, Any],
    provider_executor_implemented: bool,
) -> DynamicProviderWriteAuthorizationAssessment:
    requested_digest = grant_intent_digest(
        admission_event.device_id,
        admission_event.adapter_id,
        operation,
        parameters,
    )
    exact = bool(
        admission_event.action == "execution_admitted"
        and admission_event.grant_token_consumed
        and admission_event.token_replay_blocked
        and admission_event.operation == operation
        and admission_event.parameters == parameters
        and admission_event.intent_digest == requested_digest
    )
    blockers: list[str] = []
    if not exact:
        blockers.append("Requested provider command does not exactly match the v20 admission receipt.")
    if not provider_executor_implemented:
        blockers.append("No provider executor is implemented for the admitted adapter.")
    if admission_event.execution_supported or admission_event.provider_write_allowed:
        blockers.append("v20 admission evidence unexpectedly carries provider-write authority.")
    if admission_event.control_authority_granted or admission_event.device_mutation_performed:
        blockers.append("v20 admission evidence already carries prohibited control effects.")
    return DynamicProviderWriteAuthorizationAssessment(
        profile_id=admission_event.profile_id,
        execution_admission_event_id=admission_event.event_id,
        requested_operation=operation,
        requested_parameters=dict(parameters),
        requested_intent_digest=requested_digest,
        exact_receipt_match=exact,
        provider_executor_implemented=provider_executor_implemented,
        preparation_ready=bool(exact and provider_executor_implemented and not blockers),
        blockers=blockers,
    )


def build_dynamic_provider_write_authorization(
    admission_event: DynamicExecutionAdmissionEvent,
    *,
    operation: str,
    parameters: dict[str, Any],
    provider_executor_implemented: bool,
) -> DynamicProviderWriteAuthorization:
    if admission_event.event_id is None:
        raise ValueError("Provider-write authorization requires persisted v20 admission evidence.")
    assessment = evaluate_dynamic_provider_write_authorization(
        admission_event,
        operation=operation,
        parameters=parameters,
        provider_executor_implemented=provider_executor_implemented,
    )
    if not assessment.preparation_ready:
        raise ValueError("Provider-write authorization denied: " + "; ".join(assessment.blockers))
    return DynamicProviderWriteAuthorization(
        profile_id=admission_event.profile_id,
        execution_admission_event_id=int(admission_event.event_id),
        execution_admission_evidence_fingerprint=admission_event.evidence_fingerprint,
        scoped_grant_event_id=admission_event.scoped_grant_event_id,
        scoped_session_event_id=admission_event.scoped_session_event_id,
        device_id=admission_event.device_id,
        adapter_id=admission_event.adapter_id,
        operation=admission_event.operation,
        parameters=dict(admission_event.parameters),
        intent_digest=admission_event.intent_digest,
        provider_executor_implemented=provider_executor_implemented,
        exact_binding=True,
        authorization_prepared=True,
    )


def build_dynamic_provider_write_authorization_event(
    admission_event: DynamicExecutionAdmissionEvent,
    authorization: DynamicProviderWriteAuthorization,
    *,
    action: ProviderWriteAuthorizationAction,
    recorded_at: str,
    prior_event: DynamicProviderWriteAuthorizationEvent | None = None,
    note: str | None = None,
) -> DynamicProviderWriteAuthorizationEvent:
    if admission_event.event_id is None:
        raise ValueError("Provider-write authorization metadata requires persisted v20 evidence.")
    if authorization.execution_admission_event_id != admission_event.event_id:
        raise ValueError("Provider-write authorization is bound to different v20 evidence.")
    if not authorization.exact_binding:
        raise ValueError("Provider-write authorization lacks exact receipt binding.")
    if authorization.provider_write_allowed or authorization.execution_supported:
        raise ValueError("v21 authorization object unexpectedly carries execution authority.")
    if authorization.control_authority_granted or authorization.device_mutation_performed:
        raise ValueError("v21 authorization object already carries prohibited control effects.")
    if prior_event is not None and prior_event.profile_id != admission_event.profile_id:
        raise ValueError("Prior provider-write authorization metadata belongs to another profile.")

    if action == "provider_authorization_prepared":
        if not authorization.authorization_prepared:
            raise ValueError("Provider-write authorization is not prepared.")
        if prior_event is not None:
            if prior_event.execution_admission_event_id == admission_event.event_id:
                if prior_event.authorization_prepared:
                    raise ValueError("Provider-write authorization is already prepared for this profile.")
                raise ValueError("This v20 admission receipt has already completed its v21 authorization lifecycle.")
            if prior_event.authorization_prepared:
                raise ValueError("A different provider-write authorization remains prepared for this profile.")
    else:
        if prior_event is None or not prior_event.authorization_prepared:
            raise ValueError("No prepared provider-write authorization exists to clear.")
        if prior_event.execution_admission_event_id != admission_event.event_id:
            raise ValueError("Provider-write authorization clear must use its originally bound v20 receipt.")

    fingerprint = provider_write_authorization_fingerprint(admission_event)
    evidence = provider_write_event_evidence_fingerprint(
        admission_event,
        fingerprint,
        recorded_at=recorded_at,
    )
    return DynamicProviderWriteAuthorizationEvent(
        recorded_at=recorded_at,
        profile_id=admission_event.profile_id,
        action=action,
        execution_admission_event_id=int(admission_event.event_id),
        execution_admission_evidence_fingerprint=admission_event.evidence_fingerprint,
        scoped_grant_event_id=admission_event.scoped_grant_event_id,
        scoped_session_event_id=admission_event.scoped_session_event_id,
        handoff_event_id=admission_event.handoff_event_id,
        grant_bridge_event_id=admission_event.grant_bridge_event_id,
        authority_eligibility_event_id=admission_event.authority_eligibility_event_id,
        registration_evidence_fingerprint=admission_event.registration_evidence_fingerprint,
        activation_event_id=admission_event.activation_event_id,
        link_event_id=admission_event.link_event_id,
        transition_event_id=admission_event.transition_event_id,
        session_fingerprint=admission_event.session_fingerprint,
        device_id=admission_event.device_id,
        adapter_id=admission_event.adapter_id,
        operation=admission_event.operation,
        parameters=dict(admission_event.parameters),
        intent_digest=admission_event.intent_digest,
        authorization_fingerprint=fingerprint,
        evidence_fingerprint=evidence,
        note=note,
        authorization_prepared=(action == "provider_authorization_prepared"),
    )


def latest_dynamic_provider_write_authorization_events(
    events: list[dict[str, Any]],
) -> dict[str, DynamicProviderWriteAuthorizationEvent]:
    latest: dict[str, DynamicProviderWriteAuthorizationEvent] = {}
    ordered = sorted(
        (DynamicProviderWriteAuthorizationEvent.model_validate(item) for item in events),
        key=lambda item: int(item.event_id or 0),
        reverse=True,
    )
    for event in ordered:
        latest.setdefault(event.profile_id, event)
    return latest


def current_dynamic_provider_write_authorization_states(
    events: list[dict[str, Any]],
) -> dict[str, CurrentDynamicProviderWriteAuthorizationState]:
    rendered: dict[str, CurrentDynamicProviderWriteAuthorizationState] = {}
    for profile_id, event in latest_dynamic_provider_write_authorization_events(events).items():
        rendered[profile_id] = CurrentDynamicProviderWriteAuthorizationState(
            profile_id=profile_id,
            event_id=event.event_id,
            execution_admission_event_id=event.execution_admission_event_id,
            authorization_prepared=event.authorization_prepared,
        )
    return rendered


def build_dynamic_provider_write_authorization_ledger_view(
    events: list[dict[str, Any]],
) -> DynamicProviderWriteAuthorizationLedgerView:
    rendered_events = [
        DynamicProviderWriteAuthorizationEvent.model_validate(item) for item in events
    ]
    rendered_events.sort(key=lambda item: int(item.event_id or 0), reverse=True)
    states = current_dynamic_provider_write_authorization_states(events)
    return DynamicProviderWriteAuthorizationLedgerView(
        event_count=len(rendered_events),
        prepared_count=sum(item.authorization_prepared for item in states.values()),
        events=rendered_events,
    )
