from __future__ import annotations

from pydantic import BaseModel, Field

from .dynamic_profile_readiness import DynamicExecutableProfileReadinessSet


class DynamicExecutionLinkPrerequisite(BaseModel):
    key: str
    description: str
    implemented: bool = True
    satisfied: bool = False
    reason: str


class DynamicExecutionLinkContract(BaseModel):
    profile_id: str
    device_id: str
    adapter_id: str
    operation: str
    dynamic_profile_current: bool = False
    prerequisite_count: int = 0
    satisfied_count: int = 0
    blockers: list[str] = Field(default_factory=list)
    prerequisites: list[DynamicExecutionLinkPrerequisite] = Field(default_factory=list)
    read_only_contract: bool = True
    execution_lookup_linked: bool = False
    execution_link_supported: bool = False
    execution_link_ready: bool = False
    armable: bool = False
    activation_supported: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicExecutionLinkContractSet(BaseModel):
    contract_count: int = 0
    contracts: list[DynamicExecutionLinkContract] = Field(default_factory=list)
    read_only_contracts: bool = True
    execution_lookup_linked: bool = False
    execution_link_supported: bool = False
    execution_link_ready_count: int = 0
    activation_supported: bool = False
    control_authority_granted: bool = False


def build_dynamic_execution_link_contracts(
    readiness: DynamicExecutableProfileReadinessSet,
    *,
    physical_control_enabled: bool,
    control_scopes_empty: bool,
    operator_broker_enabled: bool,
    operator_lease_active: bool,
    explicit_operator_authorization_supported: bool = False,
    audited_lookup_link_available: bool = False,
    audited_unlink_available: bool = False,
    control_credential_configured: bool = False,
    provider_executor_enabled_by_adapter: dict[str, bool] | None = None,
    linked_profile_ids: set[str] | None = None,
) -> DynamicExecutionLinkContractSet:
    contracts: list[DynamicExecutionLinkContract] = []
    provider_executor_enabled_by_adapter = provider_executor_enabled_by_adapter or {}
    linked_profile_ids = linked_profile_ids or set()
    mechanism_supported = bool(
        explicit_operator_authorization_supported
        and audited_lookup_link_available
        and audited_unlink_available
    )
    for profile in readiness.profiles:
        prerequisites = [
            DynamicExecutionLinkPrerequisite(
                key="dynamic_profile.current",
                description="The dynamic executable profile must still match current evidence, structure, and fresh baseline.",
                satisfied=profile.current,
                reason=("Dynamic executable profile readiness is current." if profile.current else "Dynamic executable profile readiness is blocked or stale."),
            ),
            DynamicExecutionLinkPrerequisite(
                key="link.explicit_operator_authorization",
                description="A paired operator must explicitly authorize execution-lookup linkage for this exact profile.",
                implemented=explicit_operator_authorization_supported,
                satisfied=False,
                reason=(
                    "Paired-operator + CSRF execution-link authorization is implemented and must be invoked explicitly."
                    if explicit_operator_authorization_supported
                    else "No dynamic-profile execution-link authorization action or ledger is implemented."
                ),
            ),
            DynamicExecutionLinkPrerequisite(
                key="link.audited_lookup_link",
                description="An audited linkage mechanism must connect an approved dynamic profile to the safe-control lookup.",
                implemented=audited_lookup_link_available,
                satisfied=audited_lookup_link_available,
                reason=(
                    "Audited dynamic lookup linkage is implemented but requires explicit operator authorization."
                    if audited_lookup_link_available
                    else "Dynamic profiles remain intentionally outside safe_control_profile() and _PROFILES."
                ),
            ),
            DynamicExecutionLinkPrerequisite(
                key="link.audited_unlink",
                description="An audited fail-closed unlink/revocation mechanism must exist before linkage can be supported.",
                implemented=audited_unlink_available,
                satisfied=audited_unlink_available,
                reason=(
                    "Audited dynamic execution-link unlink/revocation is implemented."
                    if audited_unlink_available
                    else "No dynamic execution-link unlink/revocation mechanism is implemented."
                ),
            ),
            DynamicExecutionLinkPrerequisite(
                key="link.runtime_revalidation",
                description="Current evidence, structure, identity, and runtime baseline must be revalidated before linkage.",
                satisfied=profile.current,
                reason=("Current dynamic readiness supplies runtime revalidation." if profile.current else "Runtime revalidation is not currently satisfied."),
            ),
            DynamicExecutionLinkPrerequisite(
                key="safety.physical_control_disabled",
                description="Physical device control must remain globally disabled while linkage is not authorized.",
                satisfied=not physical_control_enabled,
                reason=("Global physical control is disabled." if not physical_control_enabled else "Global physical control is enabled."),
            ),
            DynamicExecutionLinkPrerequisite(
                key="safety.control_scopes_empty",
                description="Device, adapter, and operation control scopes must remain empty during this phase.",
                satisfied=control_scopes_empty,
                reason=("Physical-control scopes are empty." if control_scopes_empty else "One or more physical-control scopes are configured."),
            ),
            DynamicExecutionLinkPrerequisite(
                key="safety.operator_broker_disabled",
                description="The operator physical-control broker must remain disabled during this phase.",
                satisfied=not operator_broker_enabled,
                reason=("Operator control broker is disabled." if not operator_broker_enabled else "Operator control broker is enabled."),
            ),
            DynamicExecutionLinkPrerequisite(
                key="safety.operator_lease_inactive",
                description="No active operator control lease may exist during this phase.",
                satisfied=not operator_lease_active,
                reason=("No active operator control lease exists." if not operator_lease_active else "An operator control lease is active."),
            ),
            DynamicExecutionLinkPrerequisite(
                key="safety.control_credential_unconfigured",
                description="No physical-control credential may be configured while dynamic lookup linkage is being introduced.",
                satisfied=not control_credential_configured,
                reason=("No control credential is configured." if not control_credential_configured else "A physical-control credential is configured."),
            ),
            DynamicExecutionLinkPrerequisite(
                key="safety.provider_executor_disabled",
                description="The selected adapter provider write gate must remain disabled during this phase.",
                satisfied=not provider_executor_enabled_by_adapter.get(profile.adapter_id, False),
                reason=(
                    "The provider write gate is disabled."
                    if not provider_executor_enabled_by_adapter.get(profile.adapter_id, False)
                    else f"The provider write gate is enabled: {profile.adapter_id}"
                ),
            ),
        ]
        blockers = [item.reason for item in prerequisites if not item.satisfied]
        linked = profile.profile_id in linked_profile_ids
        action_ready = bool(
            mechanism_supported and not linked
            and all(
                item.satisfied
                for item in prerequisites
                if item.key != "link.explicit_operator_authorization"
            )
        )
        contracts.append(DynamicExecutionLinkContract(
            profile_id=profile.profile_id,
            device_id=profile.device_id,
            adapter_id=profile.adapter_id,
            operation=profile.operation,
            dynamic_profile_current=profile.current,
            prerequisite_count=len(prerequisites),
            satisfied_count=sum(item.satisfied for item in prerequisites),
            blockers=blockers,
            prerequisites=prerequisites,
            read_only_contract=True,
            execution_lookup_linked=linked,
            execution_link_supported=mechanism_supported,
            execution_link_ready=action_ready,
        ))

    contracts.sort(key=lambda item: (item.device_id, item.profile_id))
    return DynamicExecutionLinkContractSet(
        contract_count=len(contracts),
        contracts=contracts,
        execution_lookup_linked=bool(linked_profile_ids),
        execution_link_supported=mechanism_supported,
        execution_link_ready_count=sum(item.execution_link_ready for item in contracts),
    )
