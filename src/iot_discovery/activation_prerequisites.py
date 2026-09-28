from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .auth import authorize
from .activation_decisions import activation_decision_fingerprint, latest_activation_decisions
from .control_execution import control_executor_enabled, has_control_executor
from .control_policy import current_control_policy
from .inactive_profile_readiness import InactiveProfileReadinessSet
from .operator_control import current_operator_control_lease, current_operator_control_policy


class ActivationPrerequisite(BaseModel):
    key: str
    category: str
    description: str
    implemented: bool = True
    satisfied: bool = False
    required: bool = True
    reason: str


class ActivationPrerequisiteContract(BaseModel):
    profile_id: str
    proposal_id: str
    device_id: str
    device_name: str
    adapter_id: str
    operation: str
    profile_current: bool = False
    activation_evidence_fingerprint: str = ""
    activation_decision_status: str = "unreviewed"
    activation_decision_id: int | None = None
    activation_decision_current: bool = False
    prerequisite_count: int = 0
    satisfied_count: int = 0
    unsatisfied_count: int = 0
    unimplemented_count: int = 0
    prerequisites: list[ActivationPrerequisite] = Field(default_factory=list)
    all_prerequisites_satisfied: bool = False
    activation_supported: bool = False
    activation_ready: bool = False
    activation_performed: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class ActivationPrerequisiteContractSet(BaseModel):
    contract_count: int = 0
    contracts: list[ActivationPrerequisiteContract] = Field(default_factory=list)
    read_only_contracts: bool = True
    activation_supported: bool = False
    activation_ready_count: int = 0
    activation_performed: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


def _item(
    key: str, category: str, description: str, satisfied: bool, reason: str, *, implemented: bool = True,
) -> ActivationPrerequisite:
    return ActivationPrerequisite(
        key=key, category=category, description=description,
        implemented=implemented, satisfied=bool(satisfied), reason=reason,
    )


def build_activation_prerequisite_contracts(
    records: list[dict[str, Any]], readiness: InactiveProfileReadinessSet,
    activation_decisions: list[dict[str, Any]] | None = None,
) -> ActivationPrerequisiteContractSet:
    readiness_by_profile = {item.profile_id: item for item in readiness.profiles}
    control = current_control_policy()
    broker = current_operator_control_policy()
    lease = current_operator_control_lease()
    control_token = authorize("control", None)
    latest_approvals = latest_activation_decisions(activation_decisions or [])
    contracts: list[ActivationPrerequisiteContract] = []

    for record in records:
        profile_id = str(record.get("profile_id") or "")
        proposal_id = str(record.get("proposal_id") or "")
        device_id = str(record.get("device_id") or "")
        adapter_id = str(record.get("adapter_id") or "")
        operation = str(record.get("operation") or "")
        current = bool(readiness_by_profile.get(profile_id) and readiness_by_profile[profile_id].current)
        executor_implemented = has_control_executor(adapter_id)
        executor_enabled = control_executor_enabled(adapter_id) if executor_implemented else False
        approval = latest_approvals.get(profile_id)
        approval_fingerprint = activation_decision_fingerprint(record)
        approval_current = bool(approval and str(approval.get("evidence_fingerprint") or "") == approval_fingerprint)
        approval_satisfied = bool(
            current and approval_current and approval and approval.get("decision") == "approved"
        )
        approval_status = "unreviewed"
        if approval is None:
            approval_reason = "No activation approval decision has been recorded."
        elif not approval_current:
            approval_status = "stale"
            approval_reason = "Recorded activation decision evidence no longer matches this inactive profile."
        elif approval.get("decision") == "rejected":
            approval_status = "rejected"
            approval_reason = "Latest activation decision rejects promotion consideration."
        elif not current:
            approval_status = "stale"
            approval_reason = "Activation approval cannot satisfy while inactive-profile readiness is not current."
        else:
            approval_status = "approved"
            approval_reason = "Latest activation decision explicitly approves promotion consideration."

        prerequisites = [
            _item(
                "profile.current", "structural",
                "Stored inactive profile still matches current reviewed evidence, structure, and target contract.",
                current,
                "Current inactive-profile readiness assessment passes." if current
                else "Inactive profile does not currently pass the readiness assessment.",
            ),
            _item(
                "activation.explicit_approval", "approval",
                "A separate explicit human activation approval must exist after inactive-profile review.",
                approval_satisfied, approval_reason, implemented=True,
            ),
            _item(
                "activation.executable_profile_promotion", "promotion",
                "A reviewed inactive profile must be promoted through a dedicated audited path into the executable safe-control registry.",
                False,
                "Inactive reviewed profiles are intentionally isolated from executable safe-control profiles; no promotion path is implemented.",
                implemented=False,
            ),
            _item(
                "broker.enabled", "authority",
                "The server-side operator control broker must be explicitly enabled.",
                broker.enabled, broker.reason,
            ),
            _item(
                "broker.profile_scope", "authority",
                "The resulting executable profile must be explicitly scoped for operator control.",
                profile_id in broker.allowed_profiles,
                "Current broker profile scope includes this profile identifier."
                if profile_id in broker.allowed_profiles
                else "Current broker profile scope does not include this profile identifier.",
            ),
            _item(
                "control.token_configured", "authority",
                "A server-side control credential must be configured.",
                control_token.configured, control_token.reason,
            ),
            _item(
                "control.global_enabled", "authority",
                "Global mutating control must be explicitly enabled.",
                control.enabled, control.reason,
            ),
            _item(
                "control.device_scope", "authority",
                "The target device must be explicitly included in the control policy.",
                device_id in control.allowed_devices,
                "Device is present in the current write scope." if device_id in control.allowed_devices
                else "Device is not present in the current write scope.",
            ),
            _item(
                "control.adapter_scope", "authority",
                "The target adapter must be explicitly included in the control policy.",
                adapter_id in control.allowed_adapters,
                "Adapter is present in the current write scope." if adapter_id in control.allowed_adapters
                else "Adapter is not present in the current write scope.",
            ),
            _item(
                "control.operation_scope", "authority",
                "The reviewed operation must be explicitly included in the control policy.",
                operation in control.allowed_operations,
                "Operation is present in the current write scope." if operation in control.allowed_operations
                else "Operation is not present in the current write scope.",
            ),
            _item(
                "executor.implemented", "execution",
                "A bounded control executor must exist for the reviewed adapter.",
                executor_implemented,
                "A control executor exists for the adapter." if executor_implemented
                else "No control executor exists for the adapter.",
            ),
            _item(
                "executor.provider_gate", "execution",
                "Any adapter-specific mutating provider gate must be explicitly enabled.",
                executor_enabled,
                "The adapter executor/provider write gate is enabled." if executor_enabled
                else "The adapter executor/provider write gate is disabled or unavailable.",
            ),
            _item(
                "lease.active", "runtime",
                "A bounded server-side safe-control lease must be active at execution time.",
                lease.active, lease.reason,
            ),
        ]
        satisfied_count = sum(item.satisfied for item in prerequisites)
        unimplemented_count = sum(not item.implemented for item in prerequisites)
        all_satisfied = all(item.satisfied for item in prerequisites)
        contracts.append(ActivationPrerequisiteContract(
            profile_id=profile_id, proposal_id=proposal_id,
            device_id=device_id, device_name=str(record.get("device_name") or ""),
            adapter_id=adapter_id, operation=operation, profile_current=current,
            activation_evidence_fingerprint=approval_fingerprint,
            activation_decision_status=approval_status,
            activation_decision_id=int(approval["id"]) if approval else None,
            activation_decision_current=approval_current and current,
            prerequisite_count=len(prerequisites), satisfied_count=satisfied_count,
            unsatisfied_count=len(prerequisites) - satisfied_count,
            unimplemented_count=unimplemented_count, prerequisites=prerequisites,
            all_prerequisites_satisfied=all_satisfied,
        ))

    contracts.sort(key=lambda item: (item.device_name.lower(), item.adapter_id, item.operation, item.profile_id))
    return ActivationPrerequisiteContractSet(contract_count=len(contracts), contracts=contracts)
