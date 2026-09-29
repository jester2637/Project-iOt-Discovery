from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from .dynamic_executable_profiles import DynamicExecutableProfileRecord
from .dynamic_execution_link_contract import DynamicExecutionLinkContractSet
from .dynamic_link_reconciliation import DynamicLinkReconciliationSet
from .dynamic_profile_readiness import DynamicExecutableProfileReadinessSet


LifecycleStage = Literal[
    "registered_stale",
    "registered_current",
    "ready_to_link",
    "linked_quarantined",
    "link_inconsistent",
]


class DynamicExecutionLifecycleItem(BaseModel):
    profile_id: str
    device_id: str
    adapter_id: str
    operation: str
    registered: bool = True
    dynamic_profile_current: bool = False
    execution_link_supported: bool = False
    execution_link_ready: bool = False
    runtime_linked: bool = False
    ledger_linked: bool = False
    reconciliation_healthy: bool = False
    lifecycle_stage: LifecycleStage = "registered_stale"
    link_blockers: list[str] = Field(default_factory=list)
    remaining_authority_blockers: list[str] = Field(default_factory=list)
    next_safe_action: str
    physical_control_transition_supported: bool = False
    armable: bool = False
    activation_supported: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicExecutionLifecycleSet(BaseModel):
    profile_count: int = 0
    registered_stale_count: int = 0
    ready_to_link_count: int = 0
    linked_quarantined_count: int = 0
    link_inconsistent_count: int = 0
    profiles: list[DynamicExecutionLifecycleItem] = Field(default_factory=list)
    read_only_status: bool = True
    physical_control_transition_supported: bool = False
    authority_ready_count: int = 0
    control_authority_granted: bool = False

_AUTHORITY_BLOCKERS = [
    "No dynamic-profile arm/activate state transition is implemented.",
    "Fail-closed reconciliation requires physical-control gates to remain closed while linked.",
    "Execution-lookup linkage grants no physical-control authority.",
    "No dynamic-profile physical-control transition has been authorized.",
]


def build_dynamic_execution_lifecycle(
    records: list[dict[str, Any]],
    readiness: DynamicExecutableProfileReadinessSet,
    link_contracts: DynamicExecutionLinkContractSet,
    reconciliation: DynamicLinkReconciliationSet,
) -> DynamicExecutionLifecycleSet:
    readiness_by_id = {item.profile_id: item for item in readiness.profiles}
    contract_by_id = {item.profile_id: item for item in link_contracts.contracts}
    reconcile_by_id = {item.profile_id: item for item in reconciliation.items}
    rendered: list[DynamicExecutionLifecycleItem] = []

    for raw in records:
        record = DynamicExecutableProfileRecord.model_validate(raw)
        profile = record.profile
        current = readiness_by_id.get(record.profile_id)
        contract = contract_by_id.get(record.profile_id)
        reconcile = reconcile_by_id.get(record.profile_id)
        current_ok = bool(current and current.current)
        runtime_linked = bool(reconcile and reconcile.runtime_linked)
        ledger_linked = bool(reconcile and reconcile.ledger_linked)
        reconciliation_healthy = bool(
            reconcile
            and runtime_linked
            and ledger_linked
            and not reconcile.should_revoke_runtime
            and not reconcile.should_close_ledger
        )
        if reconcile and (reconcile.should_revoke_runtime or reconcile.should_close_ledger):
            stage: LifecycleStage = "link_inconsistent"
            next_action = "Allow fail-closed reconciliation to complete before any further progression."
        elif reconciliation_healthy and current_ok:
            stage = "linked_quarantined"
            next_action = "Keep the linked profile quarantined; any physical-control transition requires separate explicit authorization and design."
        elif current_ok and contract and contract.execution_link_ready:
            stage = "ready_to_link"
            next_action = "A paired operator may explicitly link this profile; linkage still grants no device-control authority."
        elif current_ok:
            stage = "registered_current"
            next_action = "Resolve current link blockers without opening physical-control gates."
        else:
            stage = "registered_stale"
            next_action = "Refresh or re-approve evidence and baseline state before considering linkage."
        rendered.append(DynamicExecutionLifecycleItem(
            profile_id=record.profile_id,
            device_id=profile.device_id,
            adapter_id=profile.adapter_id,
            operation=profile.operation,
            dynamic_profile_current=current_ok,
            execution_link_supported=bool(contract and contract.execution_link_supported),
            execution_link_ready=bool(contract and contract.execution_link_ready),
            runtime_linked=runtime_linked,
            ledger_linked=ledger_linked,
            reconciliation_healthy=reconciliation_healthy,
            lifecycle_stage=stage,
            link_blockers=(
                list(contract.blockers)
                if contract is not None
                else ["Dynamic execution-link contract is missing."]
            ),
            remaining_authority_blockers=list(_AUTHORITY_BLOCKERS),
            next_safe_action=next_action,
        ))

    rendered.sort(key=lambda item: (item.device_id, item.profile_id))
    return DynamicExecutionLifecycleSet(
        profile_count=len(rendered),
        registered_stale_count=sum(
            item.lifecycle_stage == "registered_stale" for item in rendered
        ),
        ready_to_link_count=sum(
            item.lifecycle_stage == "ready_to_link" for item in rendered
        ),
        linked_quarantined_count=sum(
            item.lifecycle_stage == "linked_quarantined" for item in rendered
        ),
        link_inconsistent_count=sum(
            item.lifecycle_stage == "link_inconsistent" for item in rendered
        ),
        profiles=rendered,
    )
