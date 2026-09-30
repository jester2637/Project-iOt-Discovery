from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, Field

from .control_sessions import SafeControlProfile
from .dynamic_execution_links import DynamicExecutionLinkEvent
from .dynamic_physical_control_authorization import CurrentDynamicPhysicalControlTransitionState


ActivationAction = Literal[
    "arm_recorded",
    "arm_cleared",
    "activation_recorded",
    "activation_cleared",
]


class DynamicActivationEvent(BaseModel):
    event_id: int | None = None
    recorded_at: str
    profile_id: str
    action: ActivationAction
    link_event_id: int
    link_evidence_fingerprint: str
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
    arm_recorded: bool = False
    activation_recorded: bool = False
    runtime_quarantine_enforced: bool = True
    physical_control_transition_performed: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class CurrentDynamicActivationState(BaseModel):
    profile_id: str
    event_id: int | None = None
    link_event_id: int | None = None
    current_link_event_id: int | None = None
    transition_event_id: int | None = None
    current_transition_event_id: int | None = None
    current_link_binding: bool = False
    current_transition_binding: bool = False
    arm_recorded: bool = False
    activation_recorded: bool = False
    runtime_quarantine_enforced: bool = True
    physical_control_transition_performed: bool = False
    control_authority_granted: bool = False


class DynamicActivationLedgerView(BaseModel):
    event_count: int = 0
    armed_profile_count: int = 0
    activation_recorded_count: int = 0
    events: list[DynamicActivationEvent] = Field(default_factory=list)
    append_only: bool = True
    metadata_only: bool = True
    runtime_quarantine_enforced: bool = True
    physical_control_transition_performed: bool = False
    control_authority_granted: bool = False


def _closed_safety(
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


def activation_evidence_fingerprint(
    profile: SafeControlProfile,
    link_event: DynamicExecutionLinkEvent,
    transition_state: CurrentDynamicPhysicalControlTransitionState,
    *,
    physical_control_enabled: bool,
    control_scopes_empty: bool,
    operator_broker_enabled: bool,
    operator_lease_active: bool,
    control_credential_configured: bool,
    provider_executor_enabled: bool,
) -> str:
    canonical = {
        "profile": profile.model_dump(mode="json"),
        "link_event_id": link_event.event_id,
        "link_evidence_fingerprint": link_event.evidence_fingerprint,
        "transition_event_id": transition_state.event_id,
        "transition_authorized": transition_state.transition_authorized,
        "quarantine_release_recorded": transition_state.quarantine_release_recorded,
        "runtime_quarantine_enforced": transition_state.runtime_quarantine_enforced,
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
    prior_event: DynamicActivationEvent | None,
    link_event: DynamicExecutionLinkEvent,
    transition_state: CurrentDynamicPhysicalControlTransitionState,
) -> bool:
    return bool(
        prior_event is not None
        and prior_event.link_event_id == link_event.event_id
        and prior_event.link_evidence_fingerprint == link_event.evidence_fingerprint
        and prior_event.transition_event_id == transition_state.event_id
    )


def build_dynamic_activation_event(
    profile: SafeControlProfile,
    link_event: DynamicExecutionLinkEvent,
    transition_state: CurrentDynamicPhysicalControlTransitionState,
    *,
    action: ActivationAction,
    recorded_at: str,
    physical_control_enabled: bool,
    control_scopes_empty: bool,
    operator_broker_enabled: bool,
    operator_lease_active: bool,
    control_credential_configured: bool,
    provider_executor_enabled: bool,
    prior_event: DynamicActivationEvent | None = None,
    note: str | None = None,
) -> DynamicActivationEvent:
    if link_event.event_id is None:
        raise ValueError("Activation metadata requires a persisted execution-link event.")
    if link_event.profile_id != profile.profile_id:
        raise ValueError("Execution-link event belongs to a different profile.")
    if transition_state.profile_id != profile.profile_id:
        raise ValueError("Physical-transition state belongs to a different profile.")
    if transition_state.event_id is None:
        raise ValueError("Activation metadata requires persisted physical-transition evidence.")
    if prior_event is not None and prior_event.profile_id != profile.profile_id:
        raise ValueError("Prior activation metadata belongs to a different profile.")

    forward = action in {"arm_recorded", "activation_recorded"}
    if forward:
        if link_event.action != "linked":
            raise ValueError("Activation metadata requires a current linked execution event.")
        if not transition_state.current_link_binding:
            raise ValueError("Physical-transition evidence is stale for the current execution link.")
        if transition_state.current_link_event_id != link_event.event_id:
            raise ValueError("Physical-transition evidence does not bind the current execution-link event.")
        if not transition_state.transition_authorized:
            raise ValueError("Current physical-transition authorization is required before activation metadata.")
        if not transition_state.quarantine_release_recorded:
            raise ValueError("Current audited quarantine-release metadata is required before activation metadata.")
        if not transition_state.runtime_quarantine_enforced:
            raise ValueError("Runtime quarantine must remain enforced during activation metadata recording.")
        if not _closed_safety(
            physical_control_enabled=physical_control_enabled,
            control_scopes_empty=control_scopes_empty,
            operator_broker_enabled=operator_broker_enabled,
            operator_lease_active=operator_lease_active,
            control_credential_configured=control_credential_configured,
            provider_executor_enabled=provider_executor_enabled,
        ):
            raise ValueError("Activation metadata requires every physical-control safety gate to remain closed.")

    prior_bound = _prior_bound_to_current(prior_event, link_event, transition_state)
    prior_arm_raw = bool(prior_event and prior_event.arm_recorded)
    prior_activation_raw = bool(prior_event and prior_event.activation_recorded)
    prior_arm_current = bool(prior_bound and prior_arm_raw)
    prior_activation_current = bool(prior_bound and prior_activation_raw)

    if action == "arm_recorded" and prior_arm_current:
        raise ValueError("Arm metadata is already current.")
    if action == "activation_recorded":
        if not prior_arm_current:
            if prior_arm_raw and prior_event is not None:
                if (
                    prior_event.link_event_id != link_event.event_id
                    or prior_event.link_evidence_fingerprint != link_event.evidence_fingerprint
                ):
                    raise ValueError("Arm metadata is stale for the current execution link.")
                if prior_event.transition_event_id != transition_state.event_id:
                    raise ValueError("Arm metadata is stale for the current physical-transition evidence.")
            raise ValueError("Activation metadata requires current arm metadata.")
        if prior_activation_current:
            raise ValueError("Activation metadata is already current.")
    if action == "activation_cleared" and not prior_activation_raw:
        raise ValueError("No activation metadata exists to clear.")
    if action == "arm_cleared":
        if not prior_arm_raw:
            raise ValueError("No arm metadata exists to clear.")
        if prior_activation_raw:
            raise ValueError("Activation metadata must be cleared before arm metadata can be cleared.")

    arm_recorded = action in {"arm_recorded", "activation_recorded", "activation_cleared"}
    activation_recorded = action == "activation_recorded"
    fingerprint = activation_evidence_fingerprint(
        profile,
        link_event,
        transition_state,
        physical_control_enabled=physical_control_enabled,
        control_scopes_empty=control_scopes_empty,
        operator_broker_enabled=operator_broker_enabled,
        operator_lease_active=operator_lease_active,
        control_credential_configured=control_credential_configured,
        provider_executor_enabled=provider_executor_enabled,
    )
    return DynamicActivationEvent(
        recorded_at=recorded_at,
        profile_id=profile.profile_id,
        action=action,
        link_event_id=int(link_event.event_id),
        link_evidence_fingerprint=link_event.evidence_fingerprint,
        transition_event_id=int(transition_state.event_id),
        evidence_fingerprint=fingerprint,
        physical_control_enabled=physical_control_enabled,
        control_scopes_empty=control_scopes_empty,
        operator_broker_enabled=operator_broker_enabled,
        operator_lease_active=operator_lease_active,
        control_credential_configured=control_credential_configured,
        provider_executor_enabled=provider_executor_enabled,
        note=note,
        profile=profile.model_copy(deep=True),
        arm_recorded=arm_recorded,
        activation_recorded=activation_recorded,
    )


def latest_activation_state(events: list[dict[str, Any]]) -> dict[str, DynamicActivationEvent]:
    latest: dict[str, DynamicActivationEvent] = {}
    ordered = sorted(
        (DynamicActivationEvent.model_validate(item) for item in events),
        key=lambda item: int(item.event_id or 0),
        reverse=True,
    )
    for event in ordered:
        latest.setdefault(event.profile_id, event)
    return latest


def current_activation_states(
    events: list[dict[str, Any]],
    current_links: dict[str, DynamicExecutionLinkEvent],
    transition_states: dict[str, CurrentDynamicPhysicalControlTransitionState],
) -> dict[str, CurrentDynamicActivationState]:
    rendered: dict[str, CurrentDynamicActivationState] = {}
    for profile_id, event in latest_activation_state(events).items():
        link = current_links.get(profile_id)
        transition = transition_states.get(profile_id)
        current_link_id = int(link.event_id) if link is not None and link.event_id is not None else None
        current_transition_id = transition.event_id if transition is not None else None
        link_binding = bool(
            link is not None
            and link.action == "linked"
            and current_link_id == event.link_event_id
            and link.evidence_fingerprint == event.link_evidence_fingerprint
        )
        transition_binding = bool(
            transition is not None
            and transition.current_link_binding
            and transition.transition_authorized
            and transition.quarantine_release_recorded
            and transition.runtime_quarantine_enforced
            and current_transition_id == event.transition_event_id
        )
        current = bool(link_binding and transition_binding)
        rendered[profile_id] = CurrentDynamicActivationState(
            profile_id=profile_id,
            event_id=event.event_id,
            link_event_id=event.link_event_id,
            current_link_event_id=current_link_id,
            transition_event_id=event.transition_event_id,
            current_transition_event_id=current_transition_id,
            current_link_binding=link_binding,
            current_transition_binding=transition_binding,
            arm_recorded=bool(current and event.arm_recorded),
            activation_recorded=bool(current and event.activation_recorded),
        )
    return rendered


def build_dynamic_activation_ledger_view(
    events: list[dict[str, Any]],
    current_links: dict[str, DynamicExecutionLinkEvent],
    transition_states: dict[str, CurrentDynamicPhysicalControlTransitionState],
) -> DynamicActivationLedgerView:
    rendered_events = [DynamicActivationEvent.model_validate(item) for item in events]
    rendered_events.sort(key=lambda item: int(item.event_id or 0), reverse=True)
    current = current_activation_states(events, current_links, transition_states)
    return DynamicActivationLedgerView(
        event_count=len(rendered_events),
        armed_profile_count=sum(item.arm_recorded for item in current.values()),
        activation_recorded_count=sum(item.activation_recorded for item in current.values()),
        events=rendered_events,
    )
