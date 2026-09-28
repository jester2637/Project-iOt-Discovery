from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, Field

from .promotion_record_readiness import InertPromotionRecordReadinessSet


class ExecutableProfileRegistrationPrerequisite(BaseModel):
    key: str
    description: str
    implemented: bool = True
    satisfied: bool = False
    reason: str


class ExecutableProfileCandidateShape(BaseModel):
    candidate_profile_id: str
    display_name: str
    device_id: str
    adapter_id: str
    operation: str
    state_provider_id: str | None = None
    target_parameters: dict[str, Any] = Field(default_factory=dict)
    expected_ip: str | None = None
    expected_mac: str | None = None
    expected_model: str | None = None
    required_capabilities: list[str] = Field(default_factory=list)
    required_state_keys: list[str] = Field(default_factory=list)
    required_state_values: dict[str, Any] = Field(default_factory=dict)
    recovery_shape: list[dict[str, Any]] = Field(default_factory=list)
    runtime_baseline_binding_required: bool = True


class ExecutableProfileRegistrationContract(BaseModel):
    registration_contract_id: str
    promotion_record_id: str
    promotion_proposal_id: str
    inactive_profile_id: str
    activation_decision_id: int
    activation_evidence_fingerprint: str
    record_current: bool = False
    candidate: ExecutableProfileCandidateShape
    prerequisite_count: int = 0
    satisfied_count: int = 0
    blockers: list[str] = Field(default_factory=list)
    prerequisites: list[ExecutableProfileRegistrationPrerequisite] = Field(default_factory=list)
    structural_contract_only: bool = True
    executable_profile_registered: bool = False
    executable_registry_mutation_supported: bool = False
    registration_supported: bool = False
    registration_ready: bool = False
    armable: bool = False
    activation_supported: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class ExecutableProfileRegistrationContractSet(BaseModel):
    contract_count: int = 0
    registration_ready_count: int = 0
    contracts: list[ExecutableProfileRegistrationContract] = Field(default_factory=list)
    read_only_contracts: bool = True
    executable_registry_mutation_supported: bool = False
    registration_supported: bool = False
    activation_supported: bool = False
    control_authority_granted: bool = False


def _candidate_id(record: dict[str, Any]) -> str:
    canonical = json.dumps({
        "promotion_record_id": str(record.get("record_id") or ""),
        "promotion_proposal_id": str(record.get("promotion_proposal_id") or ""),
        "activation_decision_id": int(record.get("activation_decision_id") or 0),
        "activation_evidence_fingerprint": str(record.get("activation_evidence_fingerprint") or ""),
    }, sort_keys=True, separators=(",", ":"))
    return "candidate-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]


def _contract_id(record: dict[str, Any]) -> str:
    return "registration-" + hashlib.sha256(
        (str(record.get("record_id") or "") + ":" + _candidate_id(record)).encode("utf-8")
    ).hexdigest()[:20]


def build_executable_profile_registration_contracts(
    records: list[dict[str, Any]],
    readiness: InertPromotionRecordReadinessSet,
    *,
    baseline_status: dict[str, tuple[bool, str]] | None = None,
    explicit_operator_authorization_supported: bool = False,
    dynamic_registry_available: bool = False,
) -> ExecutableProfileRegistrationContractSet:
    readiness_by_id = {item.record_id: item for item in readiness.records}
    contracts: list[ExecutableProfileRegistrationContract] = []
    for record in records:
        record_id = str(record.get("record_id") or "")
        current = bool(readiness_by_id.get(record_id) and readiness_by_id[record_id].current)
        state_keys = list(record.get("required_state_keys") or [])
        candidate = ExecutableProfileCandidateShape(
            candidate_profile_id=_candidate_id(record),
            display_name=f"{str(record.get('device_name') or 'Device')} {str(record.get('operation') or 'control')}",
            device_id=str(record.get("device_id") or ""),
            adapter_id=str(record.get("adapter_id") or ""),
            operation=str(record.get("operation") or ""),
            state_provider_id=record.get("state_provider_id"),
            target_parameters=dict(record.get("target_parameters") or {}),
            expected_ip=record.get("expected_ip"),
            expected_mac=record.get("expected_mac"),
            expected_model=record.get("expected_model"),
            required_capabilities=list(record.get("required_capabilities") or []),
            required_state_keys=state_keys,
            required_state_values={},
            recovery_shape=list(record.get("recovery_shape") or []),
            runtime_baseline_binding_required=bool(state_keys),
        )
        baseline = (baseline_status or {}).get(record_id)
        baseline_implemented = baseline is not None
        baseline_satisfied = bool(baseline and baseline[0])
        baseline_reason = (
            baseline[1] if baseline is not None
            else "Runtime baseline binding has not been evaluated."
        )
        prerequisites = [
            ExecutableProfileRegistrationPrerequisite(
                key="promotion_record.current",
                description="The inert promotion record must still match current approved evidence.",
                satisfied=current,
                reason="Promotion record readiness is current." if current else "Promotion record readiness is not current.",
            ),
            ExecutableProfileRegistrationPrerequisite(
                key="registration.explicit_operator_authorization",
                description="An explicit paired-operator action must authorize each executable-registry registration.",
                implemented=explicit_operator_authorization_supported, satisfied=False,
                reason=(
                    "Paired-operator + CSRF executable-profile registration is implemented and must be invoked explicitly."
                    if explicit_operator_authorization_supported
                    else "No executable-profile registration authorization action is implemented."
                ),
            ),
            ExecutableProfileRegistrationPrerequisite(
                key="registration.runtime_baseline_binding",
                description="Required state keys must be bound to fresh runtime baseline values before an executable session can be constructed.",
                implemented=baseline_implemented, satisfied=baseline_satisfied,
                reason=baseline_reason,
            ),
            ExecutableProfileRegistrationPrerequisite(
                key="registration.dynamic_registry",
                description="A dedicated audited dynamic registry must exist separately from the hard-coded safe-control profile mapping.",
                implemented=dynamic_registry_available, satisfied=dynamic_registry_available,
                reason=(
                    "The audited dynamic executable-profile registry is available and remains separate from the execution lookup."
                    if dynamic_registry_available
                    else "The executable safe-control registry remains a code-defined immutable MappingProxyType."
                ),
            ),
        ]
        blockers = [item.reason for item in prerequisites if not item.satisfied]
        mechanisms_implemented = explicit_operator_authorization_supported and dynamic_registry_available
        contracts.append(ExecutableProfileRegistrationContract(
            registration_contract_id=_contract_id(record),
            promotion_record_id=record_id,
            promotion_proposal_id=str(record.get("promotion_proposal_id") or ""),
            inactive_profile_id=str(record.get("inactive_profile_id") or ""),
            activation_decision_id=int(record.get("activation_decision_id") or 0),
            activation_evidence_fingerprint=str(record.get("activation_evidence_fingerprint") or ""),
            record_current=current,
            candidate=candidate,
            prerequisite_count=len(prerequisites),
            satisfied_count=sum(item.satisfied for item in prerequisites),
            blockers=blockers,
            prerequisites=prerequisites,
            executable_registry_mutation_supported=dynamic_registry_available,
            registration_supported=mechanisms_implemented,
            registration_ready=False,
        ))
    contracts.sort(key=lambda item: (item.candidate.display_name.lower(), item.registration_contract_id))
    return ExecutableProfileRegistrationContractSet(
        contract_count=len(contracts),
        registration_ready_count=0,
        contracts=contracts,
        executable_registry_mutation_supported=dynamic_registry_available,
        registration_supported=(explicit_operator_authorization_supported and dynamic_registry_available),
    )
