from __future__ import annotations

from pydantic import BaseModel, Field

from .dynamic_execution_lifecycle import DynamicExecutionLifecycleSet


class PhysicalControlTransitionPrerequisite(BaseModel):
    key: str
    description: str
    implemented: bool = True
    satisfied: bool = False
    reason: str


class DynamicPhysicalControlTransitionContract(BaseModel):
    profile_id: str
    device_id: str
    adapter_id: str
    operation: str
    lifecycle_stage: str
    linked_quarantined: bool = False
    prerequisite_count: int = 0
    satisfied_count: int = 0
    blockers: list[str] = Field(default_factory=list)
    prerequisites: list[PhysicalControlTransitionPrerequisite] = Field(default_factory=list)
    read_only_contract: bool = True
    explicit_authorization_required: bool = True
    transition_authorized: bool = False
    quarantine_release_recorded: bool = False
    runtime_quarantine_enforced: bool = True
    physical_control_transition_supported: bool = False
    transition_ready: bool = False
    armable: bool = False
    activation_supported: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False

class DynamicPhysicalControlTransitionContractSet(BaseModel):
    contract_count: int = 0
    contracts: list[DynamicPhysicalControlTransitionContract] = Field(default_factory=list)
    read_only_contracts: bool = True
    physical_control_transition_supported: bool = False
    transition_ready_count: int = 0
    authority_ready_count: int = 0
    control_authority_granted: bool = False


def build_dynamic_physical_control_transition_contracts(
    lifecycle: DynamicExecutionLifecycleSet,
    *,
    physical_control_enabled: bool,
    control_scopes_empty: bool,
    operator_broker_enabled: bool,
    operator_lease_active: bool,
    control_credential_configured: bool,
    provider_executor_enabled_by_adapter: dict[str, bool] | None = None,
    explicit_transition_authorization_supported: bool = False,
    audited_quarantine_release_available: bool = False,
    audited_activation_state_available: bool = False,
    transition_authorized_by_profile: dict[str, bool] | None = None,
    quarantine_release_by_profile: dict[str, bool] | None = None,
) -> DynamicPhysicalControlTransitionContractSet:
    provider_executor_enabled_by_adapter = provider_executor_enabled_by_adapter or {}
    transition_authorized_by_profile = transition_authorized_by_profile or {}
    quarantine_release_by_profile = quarantine_release_by_profile or {}
    contracts: list[DynamicPhysicalControlTransitionContract] = []
    for item in lifecycle.profiles:
        linked_quarantined = item.lifecycle_stage == "linked_quarantined"
        provider_enabled = provider_executor_enabled_by_adapter.get(item.adapter_id, False)
        prerequisites = [
            PhysicalControlTransitionPrerequisite(
                key="profile.linked_quarantined",
                description="The dynamic profile must be current, consistently linked, and quarantined before any later authority design is considered.",
                satisfied=linked_quarantined,
                reason=(
                    "Dynamic profile is linked and quarantined with healthy reconciliation."
                    if linked_quarantined
                    else "Dynamic profile has not reached the linked-quarantined lifecycle stage."
                ),
            ),
            PhysicalControlTransitionPrerequisite(
                key="transition.explicit_user_authorization",
                description="A separate explicit user authorization must exist for the exact current execution-link event.",
                implemented=explicit_transition_authorization_supported,
                satisfied=bool(
                    explicit_transition_authorization_supported
                    and transition_authorized_by_profile.get(item.profile_id, False)
                ),
                reason=(
                    "Explicit transition authorization is current for this execution link."
                    if transition_authorized_by_profile.get(item.profile_id, False)
                    else (
                        "An explicit transition-authorization mechanism exists but no current authorization is recorded."
                        if explicit_transition_authorization_supported
                        else "No physical-control transition authorization mechanism is implemented."
                    )
                ),
            ),            PhysicalControlTransitionPrerequisite(
                key="transition.audited_quarantine_release",
                description="A fail-closed audited release record must exist for the exact current execution link without changing runtime quarantine.",
                implemented=audited_quarantine_release_available,
                satisfied=bool(
                    audited_quarantine_release_available
                    and quarantine_release_by_profile.get(item.profile_id, False)
                ),
                reason=(
                    "An audited quarantine-release record is current; runtime quarantine remains enforced."
                    if quarantine_release_by_profile.get(item.profile_id, False)
                    else (
                        "An audited quarantine-release mechanism exists but no current release is recorded."
                        if audited_quarantine_release_available
                        else "No audited quarantine-release mechanism is implemented."
                    )
                ),
            ),
            PhysicalControlTransitionPrerequisite(
                key="transition.audited_activation_state",
                description="A separately audited arm/activation state machine must exist before any profile can become authority-bearing.",
                implemented=audited_activation_state_available,
                satisfied=False,
                reason=(
                    "An audited activation-state mechanism exists but is not authorized for use."
                    if audited_activation_state_available
                    else "No dynamic-profile arm/activation state machine is implemented."
                ),
            ),
            PhysicalControlTransitionPrerequisite(
                key="safety.physical_control_disabled",
                description="Global physical control must remain disabled during this prerequisite-only phase.",
                satisfied=not physical_control_enabled,
                reason=("Global physical control remains disabled." if not physical_control_enabled else "Global physical control is enabled and violates this phase boundary."),
            ),            PhysicalControlTransitionPrerequisite(
                key="safety.control_scopes_empty",
                description="Device, adapter, and operation control scopes must remain empty during this prerequisite-only phase.",
                satisfied=control_scopes_empty,
                reason=("Physical-control scopes remain empty." if control_scopes_empty else "One or more physical-control scopes are configured and violate this phase boundary."),
            ),
            PhysicalControlTransitionPrerequisite(
                key="safety.operator_broker_disabled",
                description="The operator physical-control broker must remain disabled during this prerequisite-only phase.",
                satisfied=not operator_broker_enabled,
                reason=("Operator control broker remains disabled." if not operator_broker_enabled else "Operator control broker is enabled and violates this phase boundary."),
            ),
            PhysicalControlTransitionPrerequisite(
                key="safety.operator_lease_inactive",
                description="No active operator control lease may exist during this prerequisite-only phase.",
                satisfied=not operator_lease_active,
                reason=("No active operator control lease exists." if not operator_lease_active else "An operator control lease is active and violates this phase boundary."),
            ),
            PhysicalControlTransitionPrerequisite(
                key="safety.control_credential_unconfigured",
                description="No physical-control credential may be configured during this prerequisite-only phase.",
                satisfied=not control_credential_configured,
                reason=("No control credential is configured." if not control_credential_configured else "A control credential is configured and violates this phase boundary."),
            ),            PhysicalControlTransitionPrerequisite(
                key="safety.provider_executor_disabled",
                description="The selected adapter provider write gate must remain disabled during this prerequisite-only phase.",
                satisfied=not provider_enabled,
                reason=("The provider write gate remains disabled." if not provider_enabled else f"The provider write gate is enabled for {item.adapter_id} and violates this phase boundary."),
            ),
        ]
        blockers = [entry.reason for entry in prerequisites if not entry.satisfied]
        contracts.append(DynamicPhysicalControlTransitionContract(
            profile_id=item.profile_id,
            device_id=item.device_id,
            adapter_id=item.adapter_id,
            operation=item.operation,
            lifecycle_stage=item.lifecycle_stage,
            linked_quarantined=linked_quarantined,
            transition_authorized=transition_authorized_by_profile.get(item.profile_id, False),
            quarantine_release_recorded=quarantine_release_by_profile.get(item.profile_id, False),
            prerequisite_count=len(prerequisites),
            satisfied_count=sum(entry.satisfied for entry in prerequisites),
            blockers=blockers,
            prerequisites=prerequisites,
        ))

    contracts.sort(key=lambda entry: (entry.device_id, entry.profile_id))
    return DynamicPhysicalControlTransitionContractSet(
        contract_count=len(contracts),
        contracts=contracts,
    )