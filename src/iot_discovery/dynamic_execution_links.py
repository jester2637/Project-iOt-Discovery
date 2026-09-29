from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, Field

from .control_sessions import SafeControlProfile
from .dynamic_profile_readiness import DynamicExecutableProfileReadiness


class DynamicExecutionLinkEvent(BaseModel):
    event_id: int | None = None
    recorded_at: str
    profile_id: str
    action: Literal["linked", "unlinked"]
    evidence_fingerprint: str
    dynamic_profile_current: bool
    physical_control_enabled: bool = False
    control_scopes_empty: bool = True
    operator_broker_enabled: bool = False
    operator_lease_active: bool = False
    control_credential_configured: bool = False
    provider_executor_enabled: bool = False
    actor: Literal["operator", "reconciler"] = "operator"
    reason: str | None = None
    profile: SafeControlProfile
    execution_lookup_linked: bool = False
    physical_control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicExecutionLinkLedgerView(BaseModel):
    event_count: int = 0
    linked_profile_count: int = 0
    linked_profile_ids: list[str] = Field(default_factory=list)
    events: list[DynamicExecutionLinkEvent] = Field(default_factory=list)
    append_only: bool = True
    lookup_link_mechanism_present: bool = True
    unlink_mechanism_present: bool = True
    physical_control_enabled: bool = False
    control_authority_granted: bool = False


def execution_link_evidence_fingerprint(
    readiness: DynamicExecutableProfileReadiness | None,
    *,
    physical_control_enabled: bool,    control_scopes_empty: bool,
    operator_broker_enabled: bool,
    operator_lease_active: bool,
    control_credential_configured: bool,
    provider_executor_enabled: bool,
) -> str:
    canonical = {
        "readiness": readiness.model_dump(mode="json") if readiness is not None else None,
        "physical_control_enabled": physical_control_enabled,
        "control_scopes_empty": control_scopes_empty,
        "operator_broker_enabled": operator_broker_enabled,
        "operator_lease_active": operator_lease_active,
        "control_credential_configured": control_credential_configured,
        "provider_executor_enabled": provider_executor_enabled,
    }
    rendered = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def build_dynamic_execution_link_event(
    profile: SafeControlProfile,
    readiness: DynamicExecutableProfileReadiness | None,
    *,
    action: Literal["linked", "unlinked"],    recorded_at: str,
    physical_control_enabled: bool,
    control_scopes_empty: bool,
    operator_broker_enabled: bool,
    operator_lease_active: bool,
    control_credential_configured: bool,
    provider_executor_enabled: bool,
    actor: Literal["operator", "reconciler"] = "operator",
    reason: str | None = None,
) -> DynamicExecutionLinkEvent:
    if readiness is not None and profile.profile_id != readiness.profile_id:
        raise ValueError("Execution-link readiness belongs to a different profile.")
    if action == "linked":
        if readiness is None or not readiness.current:
            raise ValueError("Dynamic executable profile readiness is not current.")
        unsafe = (
            physical_control_enabled
            or not control_scopes_empty
            or operator_broker_enabled
            or operator_lease_active
            or control_credential_configured
            or provider_executor_enabled
        )
        if unsafe:
            raise ValueError("Execution linkage requires every physical-control safety gate to remain closed.")
    fingerprint = execution_link_evidence_fingerprint(
        readiness,
        physical_control_enabled=physical_control_enabled,
        control_scopes_empty=control_scopes_empty,
        operator_broker_enabled=operator_broker_enabled,
        operator_lease_active=operator_lease_active,
        control_credential_configured=control_credential_configured,
        provider_executor_enabled=provider_executor_enabled,
    )
    return DynamicExecutionLinkEvent(
        recorded_at=recorded_at,
        profile_id=profile.profile_id,
        action=action,
        evidence_fingerprint=fingerprint,
        dynamic_profile_current=bool(readiness and readiness.current),
        physical_control_enabled=physical_control_enabled,
        control_scopes_empty=control_scopes_empty,
        operator_broker_enabled=operator_broker_enabled,
        operator_lease_active=operator_lease_active,
        control_credential_configured=control_credential_configured,
        provider_executor_enabled=provider_executor_enabled,
        actor=actor,
        reason=reason,
        profile=profile.model_copy(deep=True),
        execution_lookup_linked=(action == "linked"),
    )


def latest_link_state(events: list[dict[str, Any]]) -> dict[str, DynamicExecutionLinkEvent]:
    latest: dict[str, DynamicExecutionLinkEvent] = {}
    ordered = sorted(
        (DynamicExecutionLinkEvent.model_validate(item) for item in events),
        key=lambda item: int(item.event_id or 0),
        reverse=True,
    )
    for event in ordered:
        latest.setdefault(event.profile_id, event)
    return latest


def build_dynamic_execution_link_ledger_view(
    events: list[dict[str, Any]],
) -> DynamicExecutionLinkLedgerView:
    rendered = [DynamicExecutionLinkEvent.model_validate(item) for item in events]
    rendered.sort(key=lambda item: int(item.event_id or 0), reverse=True)
    latest = latest_link_state(events)
    linked = sorted(
        profile_id for profile_id, event in latest.items()
        if event.action == "linked"
    )
    return DynamicExecutionLinkLedgerView(
        event_count=len(rendered),
        linked_profile_count=len(linked),
        linked_profile_ids=linked,
        events=rendered,
    )
