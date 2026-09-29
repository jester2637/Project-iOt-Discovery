from __future__ import annotations

from pydantic import BaseModel, Field

from .dynamic_profile_readiness import DynamicExecutableProfileReadinessSet


class DynamicLinkReconciliationItem(BaseModel):
    profile_id: str
    runtime_linked: bool = False
    ledger_linked: bool = False
    readiness_present: bool = False
    dynamic_profile_current: bool = False
    safety_closed: bool = False
    should_revoke_runtime: bool = False
    should_close_ledger: bool = False
    reasons: list[str] = Field(default_factory=list)


class DynamicLinkReconciliationSet(BaseModel):
    linked_runtime_count: int = 0
    linked_ledger_count: int = 0
    healthy_count: int = 0
    revoke_runtime_count: int = 0
    close_ledger_count: int = 0
    items: list[DynamicLinkReconciliationItem] = Field(default_factory=list)
    fail_closed_only: bool = True
    can_create_links: bool = False
    control_authority_granted: bool = False

def assess_dynamic_link_reconciliation(
    readiness: DynamicExecutableProfileReadinessSet,
    *,
    runtime_linked_profile_ids: set[str],
    ledger_linked_profile_ids: set[str],
    physical_control_enabled: bool,
    control_scopes_empty: bool,
    operator_broker_enabled: bool,
    operator_lease_active: bool,
    control_credential_configured: bool,
    provider_executor_enabled_by_adapter: dict[str, bool],
) -> DynamicLinkReconciliationSet:
    readiness_by_id = {item.profile_id: item for item in readiness.profiles}
    profile_ids = sorted(runtime_linked_profile_ids | ledger_linked_profile_ids)
    items: list[DynamicLinkReconciliationItem] = []
    common_safety_closed = not (
        physical_control_enabled
        or not control_scopes_empty
        or operator_broker_enabled
        or operator_lease_active
        or control_credential_configured
    )
    for profile_id in profile_ids:
        current = readiness_by_id.get(profile_id)
        runtime_linked = profile_id in runtime_linked_profile_ids
        ledger_linked = profile_id in ledger_linked_profile_ids
        reasons: list[str] = []
        if current is None:
            reasons.append("Dynamic profile readiness is missing.")
        elif not current.current:
            reasons.extend(current.blockers or ["Dynamic profile readiness is stale."])
        provider_enabled = bool(
            current and provider_executor_enabled_by_adapter.get(current.adapter_id, False)
        )
        safety_closed = common_safety_closed and not provider_enabled
        if physical_control_enabled:
            reasons.append("Global physical control is enabled.")
        if not control_scopes_empty:
            reasons.append("Physical-control scopes are configured.")
        if operator_broker_enabled:
            reasons.append("Operator control broker is enabled.")
        if operator_lease_active:
            reasons.append("An operator control lease is active.")
        if control_credential_configured:
            reasons.append("A physical-control credential is configured.")
        if provider_enabled:
            reasons.append("The linked profile provider write gate is enabled.")
        if runtime_linked and not ledger_linked:
            reasons.append("Runtime lookup is linked without a current linked ledger state.")
        if ledger_linked and not runtime_linked:
            reasons.append("Ledger says linked but runtime lookup is not linked.")
        healthy = bool(
            runtime_linked and ledger_linked and current is not None
            and current.current and safety_closed and not reasons
        )
        should_revoke_runtime = runtime_linked and not healthy
        should_close_ledger = ledger_linked and not healthy
        items.append(DynamicLinkReconciliationItem(
            profile_id=profile_id,
            runtime_linked=runtime_linked,
            ledger_linked=ledger_linked,
            readiness_present=current is not None,
            dynamic_profile_current=bool(current and current.current),
            safety_closed=safety_closed,
            should_revoke_runtime=should_revoke_runtime,
            should_close_ledger=should_close_ledger,
            reasons=reasons,
        ))

    return DynamicLinkReconciliationSet(
        linked_runtime_count=len(runtime_linked_profile_ids),
        linked_ledger_count=len(ledger_linked_profile_ids),
        healthy_count=sum(
            item.runtime_linked and item.ledger_linked
            and not item.should_revoke_runtime and not item.should_close_ledger
            for item in items
        ),
        revoke_runtime_count=sum(item.should_revoke_runtime for item in items),
        close_ledger_count=sum(item.should_close_ledger for item in items),
        items=items,
    )
