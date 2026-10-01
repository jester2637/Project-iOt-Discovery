from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from .control_sessions import SafeControlProfile
from .dynamic_authority_eligibility import (
    CurrentDynamicAuthorityEligibilityState,
    DynamicAuthorityEligibilityEvent,
)


GrantBridgeAction = Literal["bridge_prepared", "bridge_cleared"]


class DynamicGrantBridgeEvent(BaseModel):
    event_id: int | None = None
    recorded_at: str
    profile_id: str
    action: GrantBridgeAction
    authority_eligibility_event_id: int
    authority_eligibility_evidence_fingerprint: str
    registration_evidence_fingerprint: str
    activation_event_id: int
    link_event_id: int
    transition_event_id: int
    device_id: str
    adapter_id: str
    operation: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    intent_digest: str
    expires_at: str
    ttl_seconds: int
    evidence_fingerprint: str
    actor: Literal["operator"] = "operator"
    note: str | None = None
    profile: SafeControlProfile
    bridge_prepared: bool = False
    metadata_only: bool = True
    runtime_quarantine_enforced: bool = True
    grant_issuance_supported: bool = False
    control_grant_issued: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class CurrentDynamicGrantBridgeState(BaseModel):
    profile_id: str
    event_id: int | None = None
    authority_eligibility_event_id: int | None = None
    current_authority_eligibility_event_id: int | None = None
    authority_binding_current: bool = False
    intent_binding_current: bool = False
    unexpired: bool = False
    expires_at: str | None = None
    bridge_prepared: bool = False
    metadata_only: bool = True
    runtime_quarantine_enforced: bool = True
    grant_issuance_supported: bool = False
    control_grant_issued: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicGrantBridgeLedgerView(BaseModel):
    event_count: int = 0
    prepared_profile_count: int = 0
    events: list[DynamicGrantBridgeEvent] = Field(default_factory=list)
    append_only: bool = True
    metadata_only: bool = True
    runtime_quarantine_enforced: bool = True
    grant_issuance_supported: bool = False
    control_grant_issued: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


def grant_intent_digest(
    device_id: str,
    adapter_id: str,
    operation: str,
    parameters: dict[str, Any],
) -> str:
    canonical = {
        "device_id": device_id,
        "adapter_id": adapter_id,
        "operation": operation,
        "parameters": parameters,
    }
    rendered = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def grant_bridge_evidence_fingerprint(
    authority_event: DynamicAuthorityEligibilityEvent,
    *,
    intent_digest: str,
    expires_at: str,
    ttl_seconds: int,
) -> str:
    canonical = {
        "profile_id": authority_event.profile_id,
        "authority_eligibility_event_id": authority_event.event_id,
        "authority_eligibility_evidence_fingerprint": authority_event.evidence_fingerprint,
        "registration_evidence_fingerprint": authority_event.registration_evidence_fingerprint,
        "activation_event_id": authority_event.activation_event_id,
        "link_event_id": authority_event.link_event_id,
        "transition_event_id": authority_event.transition_event_id,
        "intent_digest": intent_digest,
        "expires_at": expires_at,
        "ttl_seconds": ttl_seconds,
        "runtime_quarantine_enforced": authority_event.runtime_quarantine_enforced,
    }
    rendered = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def _parse_iso(value: str) -> datetime:
    rendered = value.strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(rendered)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _profile_intent_matches(
    event: DynamicGrantBridgeEvent,
    authority_event: DynamicAuthorityEligibilityEvent,
) -> bool:
    profile = authority_event.profile
    digest = grant_intent_digest(
        profile.device_id,
        profile.adapter_id,
        profile.operation,
        profile.target_parameters,
    )
    return bool(
        event.profile_id == authority_event.profile_id
        and event.device_id == profile.device_id
        and event.adapter_id == profile.adapter_id
        and event.operation == profile.operation
        and event.parameters == profile.target_parameters
        and event.intent_digest == digest
    )


def _prior_bound_to_authority(
    prior_event: DynamicGrantBridgeEvent | None,
    authority_event: DynamicAuthorityEligibilityEvent,
) -> bool:
    return bool(
        prior_event is not None
        and authority_event.event_id is not None
        and prior_event.authority_eligibility_event_id == authority_event.event_id
        and prior_event.authority_eligibility_evidence_fingerprint
        == authority_event.evidence_fingerprint
        and prior_event.registration_evidence_fingerprint
        == authority_event.registration_evidence_fingerprint
        and prior_event.activation_event_id == authority_event.activation_event_id
        and prior_event.link_event_id == authority_event.link_event_id
        and prior_event.transition_event_id == authority_event.transition_event_id
    )


def build_dynamic_grant_bridge_event(
    authority_event: DynamicAuthorityEligibilityEvent,
    authority_state: CurrentDynamicAuthorityEligibilityState | None,
    *,
    action: GrantBridgeAction,
    recorded_at: str,
    expires_at: str,
    ttl_seconds: int,
    prior_event: DynamicGrantBridgeEvent | None = None,
    note: str | None = None,
) -> DynamicGrantBridgeEvent:
    if authority_event.event_id is None:
        raise ValueError("Grant-bridge preparation requires persisted authority-eligibility evidence.")
    if prior_event is not None and prior_event.profile_id != authority_event.profile_id:
        raise ValueError("Prior grant-bridge metadata belongs to a different profile.")
    if ttl_seconds < 5 or ttl_seconds > 300:
        raise ValueError("Grant-bridge TTL must be between 5 and 300 seconds.")
    recorded_time = _parse_iso(recorded_at)
    expiry_time = _parse_iso(expires_at)
    if expiry_time <= recorded_time:
        raise ValueError("Grant-bridge expiry must be later than its recorded time.")

    profile = authority_event.profile.model_copy(deep=True)
    intent = grant_intent_digest(
        profile.device_id,
        profile.adapter_id,
        profile.operation,
        profile.target_parameters,
    )

    if action == "bridge_prepared":
        if authority_event.action != "eligibility_recorded" or not authority_event.eligibility_recorded:
            raise ValueError("Grant-bridge preparation requires recorded authority eligibility.")
        if not authority_event.runtime_quarantine_enforced:
            raise ValueError("Runtime quarantine must remain enforced during grant-bridge preparation.")
        if authority_event.grant_issuance_supported or authority_event.control_grant_issued:
            raise ValueError("Authority-eligibility evidence is not a pre-grant metadata state.")
        if authority_event.control_authority_granted or authority_event.device_mutation_performed:
            raise ValueError("Authority-eligibility evidence already carries prohibited control effects.")
        if authority_state is None:
            raise ValueError("Grant-bridge preparation requires current authority-eligibility state.")
        if authority_state.profile_id != authority_event.profile_id:
            raise ValueError("Current authority-eligibility state belongs to a different profile.")
        if authority_state.event_id != authority_event.event_id:
            raise ValueError("Authority-eligibility evidence is stale for the current profile state.")
        if not authority_state.eligibility_recorded:
            raise ValueError("Grant-bridge preparation requires currently valid authority eligibility.")
        if not authority_state.current_registration_binding:
            raise ValueError("Grant-bridge preparation requires current registration evidence.")
        if not authority_state.current_activation_binding:
            raise ValueError("Grant-bridge preparation requires current activation evidence.")
        if not authority_state.current_profile_readiness:
            raise ValueError("Grant-bridge preparation requires current dynamic-profile readiness.")
        if not authority_state.safety_gates_closed:
            raise ValueError("Grant-bridge preparation requires all physical-control safety gates closed.")
        if not authority_state.runtime_quarantine_enforced:
            raise ValueError("Runtime quarantine must remain enforced during grant-bridge preparation.")
        if _prior_bound_to_authority(prior_event, authority_event) and bool(
            prior_event and prior_event.bridge_prepared
        ):
            try:
                still_live = _parse_iso(prior_event.expires_at) > recorded_time
            except ValueError:
                still_live = False
            if still_live:
                raise ValueError("Grant-bridge metadata is already prepared and unexpired.")
    else:
        if prior_event is None or not prior_event.bridge_prepared:
            raise ValueError("No prepared grant-bridge metadata exists to clear.")
        # Audit closure must stay bound to the original authority and intent evidence.
        authority_event_id = prior_event.authority_eligibility_event_id
        if authority_event_id != authority_event.event_id:
            raise ValueError("Grant-bridge clear must use its originally bound authority evidence.")
        profile = prior_event.profile.model_copy(deep=True)
        intent = prior_event.intent_digest
        expires_at = prior_event.expires_at
        ttl_seconds = prior_event.ttl_seconds

    evidence = grant_bridge_evidence_fingerprint(
        authority_event,
        intent_digest=intent,
        expires_at=expires_at,
        ttl_seconds=ttl_seconds,
    )
    return DynamicGrantBridgeEvent(
        recorded_at=recorded_at,
        profile_id=authority_event.profile_id,
        action=action,
        authority_eligibility_event_id=int(authority_event.event_id),
        authority_eligibility_evidence_fingerprint=authority_event.evidence_fingerprint,
        registration_evidence_fingerprint=authority_event.registration_evidence_fingerprint,
        activation_event_id=authority_event.activation_event_id,
        link_event_id=authority_event.link_event_id,
        transition_event_id=authority_event.transition_event_id,
        device_id=profile.device_id,
        adapter_id=profile.adapter_id,
        operation=profile.operation,
        parameters=dict(profile.target_parameters),
        intent_digest=intent,
        expires_at=expires_at,
        ttl_seconds=ttl_seconds,
        evidence_fingerprint=evidence,
        note=note,
        profile=profile,
        bridge_prepared=(action == "bridge_prepared"),
    )


def latest_dynamic_grant_bridge_events(
    events: list[dict[str, Any]],
) -> dict[str, DynamicGrantBridgeEvent]:
    latest: dict[str, DynamicGrantBridgeEvent] = {}
    ordered = sorted(
        (DynamicGrantBridgeEvent.model_validate(item) for item in events),
        key=lambda item: int(item.event_id or 0),
        reverse=True,
    )
    for event in ordered:
        latest.setdefault(event.profile_id, event)
    return latest


def current_dynamic_grant_bridge_states(
    events: list[dict[str, Any]],
    authority_events: dict[int, DynamicAuthorityEligibilityEvent],
    authority_states: dict[str, CurrentDynamicAuthorityEligibilityState],
    *,
    now: datetime | None = None,
) -> dict[str, CurrentDynamicGrantBridgeState]:
    current_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    rendered: dict[str, CurrentDynamicGrantBridgeState] = {}
    for profile_id, event in latest_dynamic_grant_bridge_events(events).items():
        authority_event = authority_events.get(event.authority_eligibility_event_id)
        authority_state = authority_states.get(profile_id)
        current_authority_id = (
            int(authority_state.event_id)
            if authority_state is not None and authority_state.event_id is not None
            else None
        )
        authority_binding = bool(
            authority_event is not None
            and authority_state is not None
            and current_authority_id == event.authority_eligibility_event_id
            and authority_state.eligibility_recorded
            and authority_state.current_registration_binding
            and authority_state.current_activation_binding
            and authority_state.current_profile_readiness
            and authority_state.safety_gates_closed
            and authority_state.runtime_quarantine_enforced
            and authority_event.action == "eligibility_recorded"
            and authority_event.eligibility_recorded
            and authority_event.runtime_quarantine_enforced
            and authority_event.evidence_fingerprint
            == event.authority_eligibility_evidence_fingerprint
            and authority_event.registration_evidence_fingerprint
            == event.registration_evidence_fingerprint
            and authority_event.activation_event_id == event.activation_event_id
            and authority_event.link_event_id == event.link_event_id
            and authority_event.transition_event_id == event.transition_event_id
        )
        intent_binding = bool(
            authority_event is not None
            and _profile_intent_matches(event, authority_event)
        )
        try:
            unexpired = _parse_iso(event.expires_at) > current_time
        except ValueError:
            unexpired = False
        current = bool(
            event.bridge_prepared and authority_binding and intent_binding and unexpired
        )
        rendered[profile_id] = CurrentDynamicGrantBridgeState(
            profile_id=profile_id,
            event_id=event.event_id,
            authority_eligibility_event_id=event.authority_eligibility_event_id,
            current_authority_eligibility_event_id=current_authority_id,
            authority_binding_current=authority_binding,
            intent_binding_current=intent_binding,
            unexpired=unexpired,
            expires_at=event.expires_at,
            bridge_prepared=current,
        )
    return rendered


def build_dynamic_grant_bridge_ledger_view(
    events: list[dict[str, Any]],
    authority_events: dict[int, DynamicAuthorityEligibilityEvent],
    authority_states: dict[str, CurrentDynamicAuthorityEligibilityState],
    *,
    now: datetime | None = None,
) -> DynamicGrantBridgeLedgerView:
    rendered_events = [DynamicGrantBridgeEvent.model_validate(item) for item in events]
    rendered_events.sort(key=lambda item: int(item.event_id or 0), reverse=True)
    current = current_dynamic_grant_bridge_states(
        events,
        authority_events,
        authority_states,
        now=now,
    )
    return DynamicGrantBridgeLedgerView(
        event_count=len(rendered_events),
        prepared_profile_count=sum(item.bridge_prepared for item in current.values()),
        events=rendered_events,
    )
