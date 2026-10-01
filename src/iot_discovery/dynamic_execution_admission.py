from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from .dynamic_grant_bridge import grant_intent_digest
from .dynamic_scoped_grant import (
    CurrentDynamicScopedGrantState,
    DynamicScopedGrantEvent,
)


ExecutionAdmissionAction = Literal["execution_admitted"]


class DynamicExecutionAdmissionEvent(BaseModel):
    event_id: int | None = None
    recorded_at: str
    profile_id: str
    action: ExecutionAdmissionAction = "execution_admitted"
    scoped_grant_event_id: int
    scoped_grant_evidence_fingerprint: str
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
    command_purpose: Literal["target"] = "target"
    operation: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    intent_digest: str
    token_digest: str
    grant_expires_at: str
    evidence_fingerprint: str
    actor: Literal["operator"] = "operator"
    note: str | None = None
    grant_token_consumed: bool = True
    token_replay_blocked: bool = True
    raw_token_persisted: bool = False
    read_only_decision: bool = True
    execution_supported: bool = False
    provider_write_allowed: bool = False
    provider_write_performed: bool = False
    execution_authority_available: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class CurrentDynamicExecutionAdmissionState(BaseModel):
    profile_id: str
    event_id: int | None = None
    scoped_grant_event_id: int | None = None
    scoped_session_event_id: int | None = None
    decision_recorded: bool = False
    grant_token_consumed: bool = True
    token_replay_blocked: bool = True
    raw_token_persisted: bool = False
    read_only_decision: bool = True
    execution_supported: bool = False
    provider_write_allowed: bool = False
    provider_write_performed: bool = False
    execution_authority_available: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicExecutionAdmissionAssessment(BaseModel):
    profile_id: str
    scoped_grant_event_id: int | None = None
    requested_operation: str
    requested_parameters: dict[str, Any] = Field(default_factory=dict)
    requested_intent_digest: str
    grant_current: bool = False
    exact_target_match: bool = False
    token_live_in_process: bool = False
    redemption_ready: bool = False
    blockers: list[str] = Field(default_factory=list)
    read_only_assessment: bool = True
    execution_supported: bool = False
    provider_write_allowed: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicExecutionAdmissionLedgerView(BaseModel):
    event_count: int = 0
    admitted_count: int = 0
    events: list[DynamicExecutionAdmissionEvent] = Field(default_factory=list)
    append_only: bool = True
    one_receipt_per_grant: bool = True
    grant_token_consumed: bool = True
    token_replay_blocked: bool = True
    raw_token_persisted: bool = False
    read_only_decision: bool = True
    execution_supported: bool = False
    provider_write_allowed: bool = False
    provider_write_performed: bool = False
    execution_authority_available: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


def _parse_iso(value: str) -> datetime:
    rendered = value.strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(rendered)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def execution_admission_evidence_fingerprint(
    grant_event: DynamicScopedGrantEvent,
    *,
    recorded_at: str,
) -> str:
    canonical = {
        "profile_id": grant_event.profile_id,
        "scoped_grant_event_id": grant_event.event_id,
        "scoped_grant_evidence_fingerprint": grant_event.evidence_fingerprint,
        "scoped_session_event_id": grant_event.scoped_session_event_id,
        "session_fingerprint": grant_event.session_fingerprint,
        "device_id": grant_event.device_id,
        "adapter_id": grant_event.adapter_id,
        "operation": grant_event.operation,
        "parameters": grant_event.parameters,
        "intent_digest": grant_event.intent_digest,
        "token_digest": grant_event.token_digest,
        "grant_expires_at": grant_event.expires_at,
        "recorded_at": recorded_at,
        "grant_token_consumed": True,
        "token_replay_blocked": True,
        "read_only_decision": True,
    }
    rendered = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def evaluate_dynamic_execution_admission(
    grant_event: DynamicScopedGrantEvent,
    grant_state: CurrentDynamicScopedGrantState | None,
    *,
    operation: str,
    parameters: dict[str, Any],
) -> DynamicExecutionAdmissionAssessment:
    requested_digest = grant_intent_digest(
        grant_event.device_id,
        grant_event.adapter_id,
        operation,
        parameters,
    )
    current = bool(
        grant_state is not None
        and grant_state.event_id == grant_event.event_id
        and grant_state.scoped_session_event_id == grant_event.scoped_session_event_id
        and grant_state.session_binding_current
        and grant_state.token_live_in_process
        and grant_state.unexpired
        and grant_state.grant_active
    )
    exact = bool(
        grant_event.action == "grant_issued"
        and grant_event.grant_issued
        and grant_event.command_purpose == "target"
        and grant_event.operation == operation
        and grant_event.parameters == parameters
        and grant_event.intent_digest == requested_digest
    )
    blockers: list[str] = []
    if not current:
        blockers.append("Scoped grant is not current, live, and active.")
    if not exact:
        blockers.append("Requested command does not exactly match the issued target grant.")
    if grant_event.execution_supported or grant_event.execution_authority_available:
        blockers.append("v19 grant evidence unexpectedly carries execution authority.")
    if grant_event.control_authority_granted or grant_event.device_mutation_performed:
        blockers.append("v19 grant evidence already carries prohibited control effects.")
    return DynamicExecutionAdmissionAssessment(
        profile_id=grant_event.profile_id,
        scoped_grant_event_id=grant_event.event_id,
        requested_operation=operation,
        requested_parameters=dict(parameters),
        requested_intent_digest=requested_digest,
        grant_current=current,
        exact_target_match=exact,
        token_live_in_process=bool(grant_state and grant_state.token_live_in_process),
        redemption_ready=bool(current and exact and not blockers),
        blockers=blockers,
    )


def build_dynamic_execution_admission_event(
    grant_event: DynamicScopedGrantEvent,
    grant_state: CurrentDynamicScopedGrantState | None,
    *,
    operation: str,
    parameters: dict[str, Any],
    recorded_at: str,
    token_digest: str,
    token_consumed: bool,
    note: str | None = None,
) -> DynamicExecutionAdmissionEvent:
    if grant_event.event_id is None:
        raise ValueError("Execution admission requires persisted v19 scoped-grant evidence.")
    assessment = evaluate_dynamic_execution_admission(
        grant_event,
        grant_state,
        operation=operation,
        parameters=parameters,
    )
    if not assessment.redemption_ready:
        raise ValueError("Execution admission denied: " + "; ".join(assessment.blockers))
    if token_digest != grant_event.token_digest:
        raise ValueError("Execution admission token digest does not match the issued scoped grant.")
    if not token_consumed:
        raise ValueError("Execution admission requires successful single-use grant consumption.")
    if _parse_iso(grant_event.expires_at) <= _parse_iso(recorded_at):
        raise ValueError("Scoped grant expired before execution admission was recorded.")
    if grant_event.command_purpose != "target":
        raise ValueError("v20 execution admission accepts target grants only.")

    evidence = execution_admission_evidence_fingerprint(
        grant_event,
        recorded_at=recorded_at,
    )
    return DynamicExecutionAdmissionEvent(
        recorded_at=recorded_at,
        profile_id=grant_event.profile_id,
        scoped_grant_event_id=int(grant_event.event_id),
        scoped_grant_evidence_fingerprint=grant_event.evidence_fingerprint,
        scoped_session_event_id=grant_event.scoped_session_event_id,
        handoff_event_id=grant_event.handoff_event_id,
        grant_bridge_event_id=grant_event.grant_bridge_event_id,
        authority_eligibility_event_id=grant_event.authority_eligibility_event_id,
        registration_evidence_fingerprint=grant_event.registration_evidence_fingerprint,
        activation_event_id=grant_event.activation_event_id,
        link_event_id=grant_event.link_event_id,
        transition_event_id=grant_event.transition_event_id,
        session_fingerprint=grant_event.session_fingerprint,
        device_id=grant_event.device_id,
        adapter_id=grant_event.adapter_id,
        operation=grant_event.operation,
        parameters=dict(grant_event.parameters),
        intent_digest=grant_event.intent_digest,
        token_digest=grant_event.token_digest,
        grant_expires_at=grant_event.expires_at,
        evidence_fingerprint=evidence,
        note=note,
    )


def latest_dynamic_execution_admission_events(
    events: list[dict[str, Any]],
) -> dict[str, DynamicExecutionAdmissionEvent]:
    latest: dict[str, DynamicExecutionAdmissionEvent] = {}
    ordered = sorted(
        (DynamicExecutionAdmissionEvent.model_validate(item) for item in events),
        key=lambda item: int(item.event_id or 0),
        reverse=True,
    )
    for event in ordered:
        latest.setdefault(event.profile_id, event)
    return latest


def current_dynamic_execution_admission_states(
    events: list[dict[str, Any]],
) -> dict[str, CurrentDynamicExecutionAdmissionState]:
    rendered: dict[str, CurrentDynamicExecutionAdmissionState] = {}
    for profile_id, event in latest_dynamic_execution_admission_events(events).items():
        rendered[profile_id] = CurrentDynamicExecutionAdmissionState(
            profile_id=profile_id,
            event_id=event.event_id,
            scoped_grant_event_id=event.scoped_grant_event_id,
            scoped_session_event_id=event.scoped_session_event_id,
            decision_recorded=True,
        )
    return rendered


def build_dynamic_execution_admission_ledger_view(
    events: list[dict[str, Any]],
) -> DynamicExecutionAdmissionLedgerView:
    rendered_events = [
        DynamicExecutionAdmissionEvent.model_validate(item) for item in events
    ]
    rendered_events.sort(key=lambda item: int(item.event_id or 0), reverse=True)
    return DynamicExecutionAdmissionLedgerView(
        event_count=len(rendered_events),
        admitted_count=len(rendered_events),
        events=rendered_events,
    )
