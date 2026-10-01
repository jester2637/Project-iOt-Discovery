from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from .control_sessions import SafeControlProfile, state_command
from .dynamic_grant_bridge import DynamicGrantBridgeEvent, CurrentDynamicGrantBridgeState, grant_intent_digest


QuarantineHandoffAction = Literal["handoff_authorized", "handoff_cleared"]


class DynamicQuarantineHandoffEvent(BaseModel):
    event_id: int | None = None
    recorded_at: str
    profile_id: str
    action: QuarantineHandoffAction
    grant_bridge_event_id: int
    grant_bridge_evidence_fingerprint: str
    authority_eligibility_event_id: int
    registration_evidence_fingerprint: str
    activation_event_id: int
    link_event_id: int
    transition_event_id: int
    device_id: str
    adapter_id: str
    operations: list[str] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    intent_digest: str
    scope_digest: str
    expires_at: str
    evidence_fingerprint: str
    actor: Literal["operator"] = "operator"
    note: str | None = None
    profile: SafeControlProfile
    handoff_authorized: bool = False
    metadata_only: bool = True
    exact_scope_required: bool = True
    generic_control_policy_reuse_allowed: bool = False
    dedicated_scoped_authorization_required: bool = True
    runtime_quarantine_enforced: bool = True
    runtime_link_preservation_supported: bool = False
    grant_issuance_supported: bool = False
    control_grant_issued: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class CurrentDynamicQuarantineHandoffState(BaseModel):
    profile_id: str
    event_id: int | None = None
    grant_bridge_event_id: int | None = None
    current_grant_bridge_event_id: int | None = None
    bridge_binding_current: bool = False
    scope_binding_current: bool = False
    unexpired: bool = False
    expires_at: str | None = None
    handoff_authorized: bool = False
    metadata_only: bool = True
    exact_scope_required: bool = True
    generic_control_policy_reuse_allowed: bool = False
    dedicated_scoped_authorization_required: bool = True
    runtime_quarantine_enforced: bool = True
    runtime_link_preservation_supported: bool = False
    grant_issuance_supported: bool = False
    control_grant_issued: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicQuarantineHandoffAdmission(BaseModel):
    profile_id: str
    handoff_event_id: int | None = None
    requested_device_id: str
    requested_adapter_id: str
    requested_operations: list[str] = Field(default_factory=list)
    requested_intent_digest: str
    handoff_current: bool = False
    exact_scope_match: bool = False
    admission_ready: bool = False
    blockers: list[str] = Field(default_factory=list)
    read_only_assessment: bool = True
    generic_control_policy_reuse_allowed: bool = False
    dedicated_scoped_authorization_required: bool = True
    runtime_link_preservation_supported: bool = False
    grant_issuance_supported: bool = False
    control_grant_issued: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicQuarantineHandoffLedgerView(BaseModel):
    event_count: int = 0
    authorized_profile_count: int = 0
    events: list[DynamicQuarantineHandoffEvent] = Field(default_factory=list)
    append_only: bool = True
    metadata_only: bool = True
    exact_scope_required: bool = True
    generic_control_policy_reuse_allowed: bool = False
    dedicated_scoped_authorization_required: bool = True
    runtime_quarantine_enforced: bool = True
    runtime_link_preservation_supported: bool = False
    grant_issuance_supported: bool = False
    control_grant_issued: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


def _parse_iso(value: str) -> datetime:
    rendered = value.strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(rendered)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def required_handoff_operations(profile: SafeControlProfile) -> list[str]:
    operations = {profile.operation}
    for key, value in profile.required_state.items():
        operations.add(state_command(key, value).operation)
    return sorted(operations)


def quarantine_handoff_scope_digest(profile: SafeControlProfile) -> str:
    intent = grant_intent_digest(
        profile.device_id,
        profile.adapter_id,
        profile.operation,
        profile.target_parameters,
    )
    canonical = {
        "profile_id": profile.profile_id,
        "device_id": profile.device_id,
        "adapter_id": profile.adapter_id,
        "operations": required_handoff_operations(profile),
        "intent_digest": intent,
    }
    rendered = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def quarantine_handoff_evidence_fingerprint(
    bridge_event: DynamicGrantBridgeEvent,
    *,
    scope_digest: str,
    expires_at: str,
) -> str:
    canonical = {
        "profile_id": bridge_event.profile_id,
        "grant_bridge_event_id": bridge_event.event_id,
        "grant_bridge_evidence_fingerprint": bridge_event.evidence_fingerprint,
        "authority_eligibility_event_id": bridge_event.authority_eligibility_event_id,
        "registration_evidence_fingerprint": bridge_event.registration_evidence_fingerprint,
        "activation_event_id": bridge_event.activation_event_id,
        "link_event_id": bridge_event.link_event_id,
        "transition_event_id": bridge_event.transition_event_id,
        "intent_digest": bridge_event.intent_digest,
        "scope_digest": scope_digest,
        "expires_at": expires_at,
        "runtime_quarantine_enforced": bridge_event.runtime_quarantine_enforced,
    }
    rendered = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def _prior_bound_to_bridge(
    prior_event: DynamicQuarantineHandoffEvent | None,
    bridge_event: DynamicGrantBridgeEvent,
) -> bool:
    return bool(
        prior_event is not None
        and bridge_event.event_id is not None
        and prior_event.grant_bridge_event_id == bridge_event.event_id
        and prior_event.grant_bridge_evidence_fingerprint == bridge_event.evidence_fingerprint
        and prior_event.intent_digest == bridge_event.intent_digest
    )


def build_dynamic_quarantine_handoff_event(
    bridge_event: DynamicGrantBridgeEvent,
    bridge_state: CurrentDynamicGrantBridgeState | None,
    *,
    action: QuarantineHandoffAction,
    recorded_at: str,
    prior_event: DynamicQuarantineHandoffEvent | None = None,
    note: str | None = None,
) -> DynamicQuarantineHandoffEvent:
    if bridge_event.event_id is None:
        raise ValueError("Quarantine handoff requires persisted grant-bridge evidence.")
    if prior_event is not None and prior_event.profile_id != bridge_event.profile_id:
        raise ValueError("Prior quarantine-handoff metadata belongs to a different profile.")

    recorded_time = _parse_iso(recorded_at)
    profile = bridge_event.profile.model_copy(deep=True)
    operations = required_handoff_operations(profile)
    scope_digest = quarantine_handoff_scope_digest(profile)
    expires_at = bridge_event.expires_at
    intent_digest = bridge_event.intent_digest

    if action == "handoff_authorized":
        if bridge_event.action != "bridge_prepared" or not bridge_event.bridge_prepared:
            raise ValueError("Quarantine handoff requires prepared grant-bridge evidence.")
        if not bridge_event.runtime_quarantine_enforced:
            raise ValueError("Runtime quarantine must remain enforced during handoff authorization.")
        if bridge_event.grant_issuance_supported or bridge_event.control_grant_issued:
            raise ValueError("Grant-bridge evidence is not a pre-grant metadata state.")
        if bridge_event.control_authority_granted or bridge_event.device_mutation_performed:
            raise ValueError("Grant-bridge evidence already carries prohibited control effects.")
        if bridge_state is None:
            raise ValueError("Quarantine handoff requires current grant-bridge state.")
        if bridge_state.profile_id != bridge_event.profile_id:
            raise ValueError("Current grant-bridge state belongs to a different profile.")
        if bridge_state.event_id != bridge_event.event_id:
            raise ValueError("Grant-bridge evidence is stale for the current profile state.")
        if not bridge_state.bridge_prepared or not bridge_state.unexpired:
            raise ValueError("Quarantine handoff requires an unexpired current grant bridge.")
        if not bridge_state.authority_binding_current or not bridge_state.intent_binding_current:
            raise ValueError("Quarantine handoff requires current authority and intent bindings.")
        if not bridge_state.runtime_quarantine_enforced:
            raise ValueError("Runtime quarantine must remain enforced during handoff authorization.")
        if _parse_iso(expires_at) <= recorded_time:
            raise ValueError("Grant-bridge evidence expired before handoff authorization.")
        if _prior_bound_to_bridge(prior_event, bridge_event) and bool(
            prior_event and prior_event.handoff_authorized
        ):
            try:
                still_live = _parse_iso(prior_event.expires_at) > recorded_time
            except ValueError:
                still_live = False
            if still_live:
                raise ValueError("Quarantine-handoff metadata is already authorized and unexpired.")
    else:
        if prior_event is None or not prior_event.handoff_authorized:
            raise ValueError("No authorized quarantine-handoff metadata exists to clear.")
        if prior_event.grant_bridge_event_id != bridge_event.event_id:
            raise ValueError("Quarantine-handoff clear must use its originally bound bridge evidence.")
        profile = prior_event.profile.model_copy(deep=True)
        operations = list(prior_event.operations)
        scope_digest = prior_event.scope_digest
        expires_at = prior_event.expires_at
        intent_digest = prior_event.intent_digest

    evidence = quarantine_handoff_evidence_fingerprint(
        bridge_event,
        scope_digest=scope_digest,
        expires_at=expires_at,
    )
    return DynamicQuarantineHandoffEvent(
        recorded_at=recorded_at,
        profile_id=bridge_event.profile_id,
        action=action,
        grant_bridge_event_id=int(bridge_event.event_id),
        grant_bridge_evidence_fingerprint=bridge_event.evidence_fingerprint,
        authority_eligibility_event_id=bridge_event.authority_eligibility_event_id,
        registration_evidence_fingerprint=bridge_event.registration_evidence_fingerprint,
        activation_event_id=bridge_event.activation_event_id,
        link_event_id=bridge_event.link_event_id,
        transition_event_id=bridge_event.transition_event_id,
        device_id=profile.device_id,
        adapter_id=profile.adapter_id,
        operations=operations,
        parameters=dict(profile.target_parameters),
        intent_digest=intent_digest,
        scope_digest=scope_digest,
        expires_at=expires_at,
        evidence_fingerprint=evidence,
        note=note,
        profile=profile,
        handoff_authorized=(action == "handoff_authorized"),
    )


def latest_dynamic_quarantine_handoff_events(
    events: list[dict[str, Any]],
) -> dict[str, DynamicQuarantineHandoffEvent]:
    latest: dict[str, DynamicQuarantineHandoffEvent] = {}
    ordered = sorted(
        (DynamicQuarantineHandoffEvent.model_validate(item) for item in events),
        key=lambda item: int(item.event_id or 0),
        reverse=True,
    )
    for event in ordered:
        latest.setdefault(event.profile_id, event)
    return latest


def current_dynamic_quarantine_handoff_states(
    events: list[dict[str, Any]],
    bridge_events: dict[int, DynamicGrantBridgeEvent],
    bridge_states: dict[str, CurrentDynamicGrantBridgeState],
    *,
    now: datetime | None = None,
) -> dict[str, CurrentDynamicQuarantineHandoffState]:
    current_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    rendered: dict[str, CurrentDynamicQuarantineHandoffState] = {}
    for profile_id, event in latest_dynamic_quarantine_handoff_events(events).items():
        bridge_event = bridge_events.get(event.grant_bridge_event_id)
        bridge_state = bridge_states.get(profile_id)
        current_bridge_id = (
            int(bridge_state.event_id)
            if bridge_state is not None and bridge_state.event_id is not None
            else None
        )
        bridge_binding = bool(
            bridge_event is not None
            and bridge_state is not None
            and current_bridge_id == event.grant_bridge_event_id
            and bridge_state.bridge_prepared
            and bridge_state.unexpired
            and bridge_state.authority_binding_current
            and bridge_state.intent_binding_current
            and bridge_state.runtime_quarantine_enforced
            and bridge_event.action == "bridge_prepared"
            and bridge_event.bridge_prepared
            and bridge_event.runtime_quarantine_enforced
            and bridge_event.evidence_fingerprint == event.grant_bridge_evidence_fingerprint
            and bridge_event.intent_digest == event.intent_digest
        )
        scope_binding = bool(
            bridge_event is not None
            and event.scope_digest == quarantine_handoff_scope_digest(bridge_event.profile)
            and event.device_id == bridge_event.profile.device_id
            and event.adapter_id == bridge_event.profile.adapter_id
            and event.operations == required_handoff_operations(bridge_event.profile)
            and event.parameters == bridge_event.profile.target_parameters
        )
        try:
            unexpired = _parse_iso(event.expires_at) > current_time
        except ValueError:
            unexpired = False
        current = bool(
            event.handoff_authorized and bridge_binding and scope_binding and unexpired
        )
        rendered[profile_id] = CurrentDynamicQuarantineHandoffState(
            profile_id=profile_id,
            event_id=event.event_id,
            grant_bridge_event_id=event.grant_bridge_event_id,
            current_grant_bridge_event_id=current_bridge_id,
            bridge_binding_current=bridge_binding,
            scope_binding_current=scope_binding,
            unexpired=unexpired,
            expires_at=event.expires_at,
            handoff_authorized=current,
        )
    return rendered


def evaluate_dynamic_quarantine_handoff_admission(
    event: DynamicQuarantineHandoffEvent,
    state: CurrentDynamicQuarantineHandoffState | None,
    *,
    requested_device_id: str,
    requested_adapter_id: str,
    requested_operations: set[str] | list[str],
    requested_intent_digest: str,
) -> DynamicQuarantineHandoffAdmission:
    operations = sorted(set(requested_operations))
    blockers: list[str] = []
    current = bool(
        state is not None
        and state.event_id == event.event_id
        and state.handoff_authorized
        and state.bridge_binding_current
        and state.scope_binding_current
        and state.unexpired
    )
    if not current:
        blockers.append("Quarantine handoff is not current and authorized.")
    exact = bool(
        requested_device_id == event.device_id
        and requested_adapter_id == event.adapter_id
        and operations == event.operations
        and requested_intent_digest == event.intent_digest
    )
    if not exact:
        blockers.append("Requested scoped authorization does not exactly match the sealed handoff scope.")
    return DynamicQuarantineHandoffAdmission(
        profile_id=event.profile_id,
        handoff_event_id=event.event_id,
        requested_device_id=requested_device_id,
        requested_adapter_id=requested_adapter_id,
        requested_operations=operations,
        requested_intent_digest=requested_intent_digest,
        handoff_current=current,
        exact_scope_match=exact,
        admission_ready=bool(current and exact and not blockers),
        blockers=blockers,
    )


def build_dynamic_quarantine_handoff_ledger_view(
    events: list[dict[str, Any]],
    bridge_events: dict[int, DynamicGrantBridgeEvent],
    bridge_states: dict[str, CurrentDynamicGrantBridgeState],
    *,
    now: datetime | None = None,
) -> DynamicQuarantineHandoffLedgerView:
    rendered_events = [DynamicQuarantineHandoffEvent.model_validate(item) for item in events]
    rendered_events.sort(key=lambda item: int(item.event_id or 0), reverse=True)
    current = current_dynamic_quarantine_handoff_states(
        events,
        bridge_events,
        bridge_states,
        now=now,
    )
    return DynamicQuarantineHandoffLedgerView(
        event_count=len(rendered_events),
        authorized_profile_count=sum(item.handoff_authorized for item in current.values()),
        events=rendered_events,
    )
