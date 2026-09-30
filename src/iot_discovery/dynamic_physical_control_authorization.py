from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, Field

from .control_sessions import SafeControlProfile
from .dynamic_execution_links import DynamicExecutionLinkEvent
from .dynamic_physical_control_prerequisites import DynamicPhysicalControlTransitionContract


TransitionAction = Literal[
    "transition_authorized",
    "transition_authorization_revoked",
    "quarantine_released",
    "quarantine_restored",
]


class DynamicPhysicalControlTransitionEvent(BaseModel):
    event_id: int | None = None
    recorded_at: str
    profile_id: str
    action: TransitionAction
    link_event_id: int
    link_evidence_fingerprint: str
    evidence_fingerprint: str
    dynamic_profile_current: bool = False
    linked_quarantined: bool = False
    physical_control_enabled: bool = False
    control_scopes_empty: bool = True
    operator_broker_enabled: bool = False
    operator_lease_active: bool = False
    control_credential_configured: bool = False
    provider_executor_enabled: bool = False
    actor: Literal["operator"] = "operator"
    note: str | None = None
    profile: SafeControlProfile
    transition_authorized: bool = False
    quarantine_release_recorded: bool = False
    runtime_quarantine_enforced: bool = True
    physical_control_transition_performed: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicPhysicalControlTransitionLedgerView(BaseModel):
    event_count: int = 0
    transition_authorized_count: int = 0
    quarantine_release_count: int = 0
    events: list[DynamicPhysicalControlTransitionEvent] = Field(default_factory=list)
    append_only: bool = True
    runtime_quarantine_enforced: bool = True
    physical_control_transition_performed: bool = False
    control_authority_granted: bool = False


class CurrentDynamicPhysicalControlTransitionState(BaseModel):
    profile_id: str
    event_id: int | None = None
    link_event_id: int | None = None
    current_link_event_id: int | None = None
    current_link_binding: bool = False
    transition_authorized: bool = False
    quarantine_release_recorded: bool = False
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


def transition_evidence_fingerprint(
    contract: DynamicPhysicalControlTransitionContract | None,
    link_event: DynamicExecutionLinkEvent,
    *,
    physical_control_enabled: bool,
    control_scopes_empty: bool,
    operator_broker_enabled: bool,
    operator_lease_active: bool,
    control_credential_configured: bool,
    provider_executor_enabled: bool,
) -> str:
    canonical = {
        "contract": contract.model_dump(mode="json") if contract is not None else None,
        "link_event_id": link_event.event_id,
        "link_evidence_fingerprint": link_event.evidence_fingerprint,
        "physical_control_enabled": physical_control_enabled,
        "control_scopes_empty": control_scopes_empty,
        "operator_broker_enabled": operator_broker_enabled,
        "operator_lease_active": operator_lease_active,
        "control_credential_configured": control_credential_configured,
        "provider_executor_enabled": provider_executor_enabled,
    }
    rendered = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def build_dynamic_physical_control_transition_event(
    profile: SafeControlProfile,
    contract: DynamicPhysicalControlTransitionContract | None,
    link_event: DynamicExecutionLinkEvent,
    *,
    action: TransitionAction,
    recorded_at: str,
    physical_control_enabled: bool,
    control_scopes_empty: bool,
    operator_broker_enabled: bool,
    operator_lease_active: bool,
    control_credential_configured: bool,
    provider_executor_enabled: bool,
    prior_state: CurrentDynamicPhysicalControlTransitionState | None = None,
    note: str | None = None,
) -> DynamicPhysicalControlTransitionEvent:
    if link_event.event_id is None:
        raise ValueError("Physical-control transition metadata requires a persisted execution-link event.")
    if link_event.profile_id != profile.profile_id:
        raise ValueError("Execution-link event belongs to a different profile.")
    forward = action in {"transition_authorized", "quarantine_released"}
    if forward:
        if link_event.action != "linked":
            raise ValueError("Physical-control transition metadata requires a current linked execution event.")
        if contract is None or contract.profile_id != profile.profile_id or not contract.linked_quarantined:
            raise ValueError("Dynamic profile is not currently linked and quarantined.")
        if not _closed_safety(
            physical_control_enabled=physical_control_enabled,
            control_scopes_empty=control_scopes_empty,
            operator_broker_enabled=operator_broker_enabled,
            operator_lease_active=operator_lease_active,
            control_credential_configured=control_credential_configured,
            provider_executor_enabled=provider_executor_enabled,
        ):
            raise ValueError("Transition metadata requires every physical-control safety gate to remain closed.")
    if action == "quarantine_released":
        if prior_state is None or not prior_state.transition_authorized:
            raise ValueError("Quarantine release requires current transition authorization.")
        if prior_state.link_event_id != link_event.event_id or not prior_state.current_link_binding:
            raise ValueError("Transition authorization is stale for the current execution link.")
    transition_authorized = action in {"transition_authorized", "quarantine_released", "quarantine_restored"}
    quarantine_release_recorded = action == "quarantine_released"
    fingerprint = transition_evidence_fingerprint(
        contract, link_event,
        physical_control_enabled=physical_control_enabled,
        control_scopes_empty=control_scopes_empty,
        operator_broker_enabled=operator_broker_enabled,
        operator_lease_active=operator_lease_active,
        control_credential_configured=control_credential_configured,
        provider_executor_enabled=provider_executor_enabled,
    )
    return DynamicPhysicalControlTransitionEvent(
        recorded_at=recorded_at, profile_id=profile.profile_id, action=action,
        link_event_id=int(link_event.event_id),
        link_evidence_fingerprint=link_event.evidence_fingerprint,
        evidence_fingerprint=fingerprint,
        dynamic_profile_current=bool(contract and contract.linked_quarantined),
        linked_quarantined=bool(contract and contract.linked_quarantined),
        physical_control_enabled=physical_control_enabled,
        control_scopes_empty=control_scopes_empty,
        operator_broker_enabled=operator_broker_enabled,
        operator_lease_active=operator_lease_active,
        control_credential_configured=control_credential_configured,
        provider_executor_enabled=provider_executor_enabled,
        note=note, profile=profile.model_copy(deep=True),
        transition_authorized=transition_authorized,
        quarantine_release_recorded=quarantine_release_recorded,
    )


def latest_transition_state(
    events: list[dict[str, Any]],
) -> dict[str, DynamicPhysicalControlTransitionEvent]:
    latest: dict[str, DynamicPhysicalControlTransitionEvent] = {}
    ordered = sorted(
        (DynamicPhysicalControlTransitionEvent.model_validate(item) for item in events),
        key=lambda item: int(item.event_id or 0),
        reverse=True,
    )
    for event in ordered:
        latest.setdefault(event.profile_id, event)
    return latest


def current_transition_states(
    events: list[dict[str, Any]],
    current_links: dict[str, DynamicExecutionLinkEvent],
) -> dict[str, CurrentDynamicPhysicalControlTransitionState]:
    rendered: dict[str, CurrentDynamicPhysicalControlTransitionState] = {}
    for profile_id, event in latest_transition_state(events).items():
        link = current_links.get(profile_id)
        current_link_id = int(link.event_id) if link is not None and link.event_id is not None else None
        binding = bool(
            link is not None
            and link.action == "linked"
            and current_link_id == event.link_event_id
            and link.evidence_fingerprint == event.link_evidence_fingerprint
        )
        rendered[profile_id] = CurrentDynamicPhysicalControlTransitionState(
            profile_id=profile_id,
            event_id=event.event_id,
            link_event_id=event.link_event_id,
            current_link_event_id=current_link_id,
            current_link_binding=binding,
            transition_authorized=bool(binding and event.transition_authorized),
            quarantine_release_recorded=bool(binding and event.quarantine_release_recorded),
        )
    return rendered


def build_dynamic_physical_control_transition_ledger_view(
    events: list[dict[str, Any]],
) -> DynamicPhysicalControlTransitionLedgerView:
    rendered = [DynamicPhysicalControlTransitionEvent.model_validate(item) for item in events]
    rendered.sort(key=lambda item: int(item.event_id or 0), reverse=True)
    latest = latest_transition_state(events)
    return DynamicPhysicalControlTransitionLedgerView(
        event_count=len(rendered),
        transition_authorized_count=sum(item.transition_authorized for item in latest.values()),
        quarantine_release_count=sum(item.quarantine_release_recorded for item in latest.values()),
        events=rendered,
    )
