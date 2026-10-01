from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from .control_sessions import SafeControlSession
from .dynamic_grant_bridge import grant_intent_digest
from .dynamic_quarantine_handoff import (
    CurrentDynamicQuarantineHandoffState,
    DynamicQuarantineHandoffEvent,
)
from .operator_control import safe_control_session_fingerprint


ScopedSessionAction = Literal["session_authorized", "session_cleared"]
ScopedCommandPurpose = Literal["target", "recovery"]


class DynamicScopedSessionCommand(BaseModel):
    purpose: ScopedCommandPurpose
    operation: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    intent_digest: str


class DynamicScopedSessionEvent(BaseModel):
    event_id: int | None = None
    recorded_at: str
    profile_id: str
    action: ScopedSessionAction
    handoff_event_id: int
    handoff_evidence_fingerprint: str
    grant_bridge_event_id: int
    authority_eligibility_event_id: int
    registration_evidence_fingerprint: str
    activation_event_id: int
    link_event_id: int
    transition_event_id: int
    device_id: str
    adapter_id: str
    handoff_scope_digest: str
    session_fingerprint: str
    target_intent_digest: str
    commands: list[DynamicScopedSessionCommand] = Field(default_factory=list)
    expires_at: str
    evidence_fingerprint: str
    actor: Literal["operator"] = "operator"
    note: str | None = None
    session: SafeControlSession
    session_authorized: bool = False
    metadata_only: bool = True
    fresh_baseline_bound: bool = True
    exact_command_intents_required: bool = True
    generic_control_policy_reuse_allowed: bool = False
    dedicated_scoped_authorization_required: bool = True
    runtime_quarantine_enforced: bool = True
    runtime_link_preservation_supported: bool = False
    control_grant_issuance_supported: bool = False
    control_grant_issued: bool = False
    execution_supported: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class CurrentDynamicScopedSessionState(BaseModel):
    profile_id: str
    event_id: int | None = None
    handoff_event_id: int | None = None
    current_handoff_event_id: int | None = None
    handoff_binding_current: bool = False
    session_binding_current: bool = False
    unexpired: bool = False
    expires_at: str | None = None
    session_authorized: bool = False
    metadata_only: bool = True
    fresh_baseline_bound: bool = True
    exact_command_intents_required: bool = True
    generic_control_policy_reuse_allowed: bool = False
    dedicated_scoped_authorization_required: bool = True
    runtime_quarantine_enforced: bool = True
    runtime_link_preservation_supported: bool = False
    control_grant_issuance_supported: bool = False
    control_grant_issued: bool = False
    execution_supported: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicScopedSessionAdmission(BaseModel):
    profile_id: str
    session_event_id: int | None = None
    requested_operation: str
    requested_parameters: dict[str, Any] = Field(default_factory=dict)
    requested_intent_digest: str
    session_current: bool = False
    exact_command_match: bool = False
    command_purpose: ScopedCommandPurpose | None = None
    admission_ready: bool = False
    blockers: list[str] = Field(default_factory=list)
    read_only_assessment: bool = True
    generic_control_policy_reuse_allowed: bool = False
    dedicated_scoped_authorization_required: bool = True
    runtime_link_preservation_supported: bool = False
    control_grant_issuance_supported: bool = False
    control_grant_issued: bool = False
    execution_supported: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicScopedSessionLedgerView(BaseModel):
    event_count: int = 0
    authorized_session_count: int = 0
    events: list[DynamicScopedSessionEvent] = Field(default_factory=list)
    append_only: bool = True
    metadata_only: bool = True
    fresh_baseline_bound: bool = True
    exact_command_intents_required: bool = True
    generic_control_policy_reuse_allowed: bool = False
    dedicated_scoped_authorization_required: bool = True
    runtime_quarantine_enforced: bool = True
    runtime_link_preservation_supported: bool = False
    control_grant_issuance_supported: bool = False
    control_grant_issued: bool = False
    execution_supported: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


def _parse_iso(value: str) -> datetime:
    rendered = value.strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(rendered)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def scoped_session_commands(session: SafeControlSession) -> list[DynamicScopedSessionCommand]:
    commands: list[DynamicScopedSessionCommand] = []
    target_digest = grant_intent_digest(
        session.device_id,
        session.adapter_id,
        session.operation,
        session.target_parameters,
    )
    commands.append(DynamicScopedSessionCommand(
        purpose="target",
        operation=session.operation,
        parameters=dict(session.target_parameters),
        intent_digest=target_digest,
    ))
    seen = {(session.operation, json.dumps(session.target_parameters, sort_keys=True, separators=(",", ":")))}
    for command in session.recovery_commands:
        canonical_parameters = json.dumps(command.parameters, sort_keys=True, separators=(",", ":"))
        key = (command.operation, canonical_parameters)
        if key in seen:
            continue
        seen.add(key)
        commands.append(DynamicScopedSessionCommand(
            purpose="recovery",
            operation=command.operation,
            parameters=dict(command.parameters),
            intent_digest=grant_intent_digest(
                session.device_id,
                session.adapter_id,
                command.operation,
                command.parameters,
            ),
        ))
    return commands


def scoped_session_evidence_fingerprint(
    handoff_event: DynamicQuarantineHandoffEvent,
    *,
    session_fingerprint: str,
    commands: list[DynamicScopedSessionCommand],
    expires_at: str,
) -> str:
    canonical = {
        "profile_id": handoff_event.profile_id,
        "handoff_event_id": handoff_event.event_id,
        "handoff_evidence_fingerprint": handoff_event.evidence_fingerprint,
        "handoff_scope_digest": handoff_event.scope_digest,
        "grant_bridge_event_id": handoff_event.grant_bridge_event_id,
        "authority_eligibility_event_id": handoff_event.authority_eligibility_event_id,
        "activation_event_id": handoff_event.activation_event_id,
        "link_event_id": handoff_event.link_event_id,
        "transition_event_id": handoff_event.transition_event_id,
        "session_fingerprint": session_fingerprint,
        "commands": [item.model_dump(mode="json") for item in commands],
        "expires_at": expires_at,
        "runtime_quarantine_enforced": handoff_event.runtime_quarantine_enforced,
    }
    rendered = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def _session_matches_handoff(
    session: SafeControlSession,
    handoff_event: DynamicQuarantineHandoffEvent,
) -> bool:
    return bool(
        session.profile_id == handoff_event.profile_id
        and session.device_id == handoff_event.device_id
        and session.adapter_id == handoff_event.adapter_id
        and session.operation == handoff_event.profile.operation
        and session.target_parameters == handoff_event.profile.target_parameters
        and session.baseline_state == handoff_event.profile.required_state
        and set(session.allowed_operations).issubset(set(handoff_event.operations))
    )


def build_dynamic_scoped_session_event(
    handoff_event: DynamicQuarantineHandoffEvent,
    handoff_state: CurrentDynamicQuarantineHandoffState | None,
    session: SafeControlSession,
    *,
    action: ScopedSessionAction,
    recorded_at: str,
    prior_event: DynamicScopedSessionEvent | None = None,
    note: str | None = None,
) -> DynamicScopedSessionEvent:
    if handoff_event.event_id is None:
        raise ValueError("Scoped session authorization requires persisted quarantine-handoff evidence.")
    if prior_event is not None and prior_event.profile_id != handoff_event.profile_id:
        raise ValueError("Prior scoped-session metadata belongs to a different profile.")

    recorded_time = _parse_iso(recorded_at)

    if action == "session_authorized":
        if handoff_event.action != "handoff_authorized" or not handoff_event.handoff_authorized:
            raise ValueError("Scoped session authorization requires authorized quarantine-handoff evidence.")
        if not handoff_event.runtime_quarantine_enforced:
            raise ValueError("Runtime quarantine must remain enforced during scoped session authorization.")
        if handoff_event.grant_issuance_supported or handoff_event.control_grant_issued:
            raise ValueError("Quarantine-handoff evidence is not a pre-grant metadata state.")
        if handoff_event.control_authority_granted or handoff_event.device_mutation_performed:
            raise ValueError("Quarantine-handoff evidence already carries prohibited control effects.")
        if handoff_state is None:
            raise ValueError("Scoped session authorization requires current quarantine-handoff state.")
        if handoff_state.event_id != handoff_event.event_id or not handoff_state.handoff_authorized:
            raise ValueError("Quarantine-handoff evidence is stale or no longer authorized.")
        if not handoff_state.bridge_binding_current or not handoff_state.scope_binding_current:
            raise ValueError("Scoped session authorization requires current bridge and scope bindings.")
        if not handoff_state.unexpired:
            raise ValueError("Scoped session authorization requires an unexpired quarantine handoff.")
        if not _session_matches_handoff(session, handoff_event):
            raise ValueError("Fresh safe-control session does not match the sealed quarantine-handoff scope.")
        expires_at = handoff_event.expires_at
        if _parse_iso(expires_at) <= recorded_time:
            raise ValueError("Quarantine handoff expired before scoped session authorization.")
        commands = scoped_session_commands(session)
        target = next((item for item in commands if item.purpose == "target"), None)
        if target is None or target.intent_digest != handoff_event.intent_digest:
            raise ValueError("Fresh safe-control target intent does not match the sealed quarantine handoff.")
        if any(item.operation not in handoff_event.operations for item in commands):
            raise ValueError("Fresh safe-control recovery commands exceed the sealed quarantine-handoff scope.")
        fingerprint = safe_control_session_fingerprint(session)
        if (
            prior_event is not None
            and prior_event.session_authorized
            and prior_event.handoff_event_id == handoff_event.event_id
            and prior_event.session_fingerprint == fingerprint
        ):
            try:
                if _parse_iso(prior_event.expires_at) > recorded_time:
                    raise ValueError("An identical scoped session is already authorized and unexpired.")
            except ValueError as exc:
                if str(exc).startswith("An identical scoped session"):
                    raise
    else:
        if prior_event is None or not prior_event.session_authorized:
            raise ValueError("No authorized scoped-session metadata exists to clear.")
        if prior_event.handoff_event_id != handoff_event.event_id:
            raise ValueError("Scoped-session clear must use its originally bound quarantine-handoff evidence.")
        session = prior_event.session.model_copy(deep=True)
        commands = [item.model_copy(deep=True) for item in prior_event.commands]
        fingerprint = prior_event.session_fingerprint
        expires_at = prior_event.expires_at

    evidence = scoped_session_evidence_fingerprint(
        handoff_event,
        session_fingerprint=fingerprint,
        commands=commands,
        expires_at=expires_at,
    )
    target = next((item for item in commands if item.purpose == "target"), None)
    if target is None:
        raise ValueError("Scoped session is missing its target command intent.")

    return DynamicScopedSessionEvent(
        recorded_at=recorded_at,
        profile_id=handoff_event.profile_id,
        action=action,
        handoff_event_id=int(handoff_event.event_id),
        handoff_evidence_fingerprint=handoff_event.evidence_fingerprint,
        grant_bridge_event_id=handoff_event.grant_bridge_event_id,
        authority_eligibility_event_id=handoff_event.authority_eligibility_event_id,
        registration_evidence_fingerprint=handoff_event.registration_evidence_fingerprint,
        activation_event_id=handoff_event.activation_event_id,
        link_event_id=handoff_event.link_event_id,
        transition_event_id=handoff_event.transition_event_id,
        device_id=session.device_id,
        adapter_id=session.adapter_id,
        handoff_scope_digest=handoff_event.scope_digest,
        session_fingerprint=fingerprint,
        target_intent_digest=target.intent_digest,
        commands=commands,
        expires_at=expires_at,
        evidence_fingerprint=evidence,
        note=note,
        session=session.model_copy(deep=True),
        session_authorized=(action == "session_authorized"),
    )


def latest_dynamic_scoped_session_events(
    events: list[dict[str, Any]],
) -> dict[str, DynamicScopedSessionEvent]:
    latest: dict[str, DynamicScopedSessionEvent] = {}
    ordered = sorted(
        (DynamicScopedSessionEvent.model_validate(item) for item in events),
        key=lambda item: int(item.event_id or 0),
        reverse=True,
    )
    for event in ordered:
        latest.setdefault(event.profile_id, event)
    return latest


def current_dynamic_scoped_session_states(
    events: list[dict[str, Any]],
    handoff_events: dict[int, DynamicQuarantineHandoffEvent],
    handoff_states: dict[str, CurrentDynamicQuarantineHandoffState],
    *,
    now: datetime | None = None,
) -> dict[str, CurrentDynamicScopedSessionState]:
    current_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    rendered: dict[str, CurrentDynamicScopedSessionState] = {}
    for profile_id, event in latest_dynamic_scoped_session_events(events).items():
        handoff_event = handoff_events.get(event.handoff_event_id)
        handoff_state = handoff_states.get(profile_id)
        current_handoff_id = (
            int(handoff_state.event_id)
            if handoff_state is not None and handoff_state.event_id is not None
            else None
        )
        handoff_binding = bool(
            handoff_event is not None
            and handoff_state is not None
            and current_handoff_id == event.handoff_event_id
            and handoff_state.handoff_authorized
            and handoff_state.bridge_binding_current
            and handoff_state.scope_binding_current
            and handoff_state.unexpired
            and handoff_event.action == "handoff_authorized"
            and handoff_event.handoff_authorized
            and handoff_event.evidence_fingerprint == event.handoff_evidence_fingerprint
            and handoff_event.scope_digest == event.handoff_scope_digest
        )
        recomputed_commands = scoped_session_commands(event.session)
        session_binding = bool(
            handoff_event is not None
            and _session_matches_handoff(event.session, handoff_event)
            and safe_control_session_fingerprint(event.session) == event.session_fingerprint
            and recomputed_commands == event.commands
            and event.target_intent_digest == handoff_event.intent_digest
        )
        try:
            unexpired = _parse_iso(event.expires_at) > current_time
        except ValueError:
            unexpired = False
        current = bool(
            event.session_authorized and handoff_binding and session_binding and unexpired
        )
        rendered[profile_id] = CurrentDynamicScopedSessionState(
            profile_id=profile_id,
            event_id=event.event_id,
            handoff_event_id=event.handoff_event_id,
            current_handoff_event_id=current_handoff_id,
            handoff_binding_current=handoff_binding,
            session_binding_current=session_binding,
            unexpired=unexpired,
            expires_at=event.expires_at,
            session_authorized=current,
        )
    return rendered


def evaluate_dynamic_scoped_session_admission(
    event: DynamicScopedSessionEvent,
    state: CurrentDynamicScopedSessionState | None,
    *,
    operation: str,
    parameters: dict[str, Any],
) -> DynamicScopedSessionAdmission:
    requested_digest = grant_intent_digest(
        event.device_id,
        event.adapter_id,
        operation,
        parameters,
    )
    current = bool(
        state is not None
        and state.event_id == event.event_id
        and state.session_authorized
        and state.handoff_binding_current
        and state.session_binding_current
        and state.unexpired
    )
    matched = next((
        item for item in event.commands
        if item.operation == operation
        and item.parameters == parameters
        and item.intent_digest == requested_digest
    ), None)
    blockers: list[str] = []
    if not current:
        blockers.append("Scoped session is not current and authorized.")
    if matched is None:
        blockers.append("Requested command intent is not sealed into the scoped session.")
    return DynamicScopedSessionAdmission(
        profile_id=event.profile_id,
        session_event_id=event.event_id,
        requested_operation=operation,
        requested_parameters=dict(parameters),
        requested_intent_digest=requested_digest,
        session_current=current,
        exact_command_match=matched is not None,
        command_purpose=matched.purpose if matched else None,
        admission_ready=bool(current and matched is not None and not blockers),
        blockers=blockers,
    )


def build_dynamic_scoped_session_ledger_view(
    events: list[dict[str, Any]],
    handoff_events: dict[int, DynamicQuarantineHandoffEvent],
    handoff_states: dict[str, CurrentDynamicQuarantineHandoffState],
    *,
    now: datetime | None = None,
) -> DynamicScopedSessionLedgerView:
    rendered_events = [DynamicScopedSessionEvent.model_validate(item) for item in events]
    rendered_events.sort(key=lambda item: int(item.event_id or 0), reverse=True)
    current = current_dynamic_scoped_session_states(
        events,
        handoff_events,
        handoff_states,
        now=now,
    )
    return DynamicScopedSessionLedgerView(
        event_count=len(rendered_events),
        authorized_session_count=sum(item.session_authorized for item in current.values()),
        events=rendered_events,
    )
